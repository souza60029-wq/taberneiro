"""Avisa vídeos novos dos YouTubers pelo feed RSS público (sem chave de API)."""
import datetime
import re
import urllib.request
import xml.etree.ElementTree as ET

from . import chat
from .discord_api import DiscordError
from .util import log, vlog

NS = {"a": "http://www.w3.org/2005/Atom", "yt": "http://www.youtube.com/xml/schemas/2015"}
UA = "Mozilla/5.0 (compatible; taberna-bot/1.0)"
CHANNEL_ID_RE = re.compile(r"UC[\w-]{22}")
MAX_POSTS_PER_CREATOR = 5
SEEN_LIMIT = 100
DEFAULT_MESSAGES = {
    "taberna": "🎻 O menestrel {mencao} subiu ao palco da Taberna com vídeo novo!\n{url}",
    "fora": "🧭 O bardo visitante {mencao} chegou de fora com vídeo novo pra Taberna!\n{url}",
}


def http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "pt-BR,en;q=0.8"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def enabled(cfg):
    vc = cfg.get("videos", {})
    if not vc.get("channel_id"):
        return "videos.channel_id vazio"
    if not vc.get("creators"):
        return "videos.creators vazio"
    return None


def resolve_channel_id(entry, state):
    """Aceita o ID (UC...), um link /channel/UC... ou um link @handle."""
    cache = state.setdefault("resolved", {})
    if entry in cache:
        return cache[entry]
    m = CHANNEL_ID_RE.fullmatch(entry.strip())
    if not m:
        m = re.search(r"/channel/(UC[\w-]{22})", entry)
        m = re.fullmatch(CHANNEL_ID_RE, m.group(1)) if m else None
    if m:
        cid = m.group(0)
    else:
        html = http_get(entry).decode("utf-8", "replace")
        found = (re.search(r"feeds/videos\.xml\?channel_id=(UC[\w-]{22})", html)
                 or re.search(r'"(?:channelId|externalId)":"(UC[\w-]{22})"', html))
        if not found:
            raise ValueError("não achei o ID do canal nessa página")
        cid = found.group(1)
    cache[entry] = cid
    return cid


def parse_feed(xml_bytes):
    root = ET.fromstring(xml_bytes)
    out = []
    for e in root.findall("a:entry", NS):
        vid = e.findtext("yt:videoId", namespaces=NS)
        if not vid:
            continue
        link = e.find("a:link[@rel='alternate']", NS)
        out.append({
            "id": vid,
            "title": (e.findtext("a:title", namespaces=NS) or "").strip(),
            "url": link.get("href") if link is not None else f"https://www.youtube.com/watch?v={vid}",
            "published": e.findtext("a:published", namespaces=NS),
            "author": e.findtext("a:author/a:name", namespaces=NS) or "",
        })
    return out


def _age_hours(published, now):
    try:
        dt = datetime.datetime.fromisoformat(published.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return 0.0
    return (now - dt).total_seconds() / 3600.0


def creator_kind(api, cfg, vc, creator, role_cache):
    """'taberna' ou 'fora', pelo cargo que o dono do ID tem no servidor."""
    default = creator.get("kind") or vc.get("default_kind", "fora")
    uid = creator.get("discord_id")
    if not uid:
        return default
    if uid not in role_cache:
        try:
            role_cache[uid] = set((api.get(f"/guilds/{cfg['guild_id']}/members/{uid}") or {}).get("roles", []))
        except DiscordError:
            role_cache[uid] = None  # saiu do servidor ou erro: usa o padrão
    roles = role_cache[uid]
    if roles is None:
        return default
    if vc.get("inside_role_id") and vc["inside_role_id"] in roles:
        return "taberna"
    if vc.get("outside_role_id") and vc["outside_role_id"] in roles:
        return "fora"
    return default


def render_message(vc, kind, creator, v):
    template = vc.get("messages", {}).get(kind) or DEFAULT_MESSAGES.get(kind, DEFAULT_MESSAGES["fora"])
    nome = creator.get("name") or v["author"] or "Alguém"
    uid = creator.get("discord_id")
    values = {"mencao": f"<@{uid}>" if uid else nome, "nome": nome, "titulo": v["title"], "url": v["url"]}
    try:
        text = template.format(**values)
    except (KeyError, IndexError, ValueError):
        text = DEFAULT_MESSAGES.get(kind, DEFAULT_MESSAGES["fora"]).format(**values)
    if v["url"] not in text:
        text += f"\n{v['url']}"
    cab = " ".join(x for x in (f"<@&{vc['ping']}>" if vc.get("ping") else "", vc.get("tag", "")) if x)
    if cab:  # etiqueta (e cargo a notificar) na 1ª linha: aparece na notificação
        text = f"{cab}\n{text}"
    return text


def _mencoes(vc):
    return {"roles": [vc["ping"]]} if vc.get("ping") else {"parse": []}


def _post(api, vc, channel_type, text, v, kind):
    if channel_type in (15, 16):  # fórum ou mídia: cada vídeo vira um post
        body = {"name": (v["title"] or "Novo vídeo")[:100],
                "message": {"content": text, "allowed_mentions": _mencoes(vc)}}
        tag = vc.get("forum_tags", {}).get(kind)
        if tag:
            body["applied_tags"] = [tag]
        api.post(f"/channels/{vc['channel_id']}/threads", body)
    else:
        api.post(f"/channels/{vc['channel_id']}/messages",
                 {"content": text, "allowed_mentions": _mencoes(vc)})


def run(api, cfg, state, now=None):
    vc = cfg["videos"]
    now = now or datetime.datetime.now(datetime.timezone.utc)
    st = state.setdefault("videos", {"seen": {}, "resolved": {}})
    seen_map = st.setdefault("seen", {})
    max_age = vc.get("max_age_hours", 72)
    info = api.get(f"/channels/{vc['channel_id']}") or {}
    channel_type = info.get("type")
    if channel_type in (15, 16) and not all(vc.get("forum_tags", {}).values()):
        tags = ", ".join(f"{t.get('name')} = {t.get('id')}" for t in info.get("available_tags", []))
        vlog(f"[videos] tags do fórum (para preencher forum_tags): {tags or 'nenhuma criada'}")
    posted = 0
    role_cache = {}

    for creator in vc["creators"]:
        label = creator.get("name") or creator.get("channel")
        try:
            cid = resolve_channel_id(creator["channel"], st)
            entries = parse_feed(http_get(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}"))
        except Exception as e:  # um canal com problema não derruba os outros
            log(f"[videos] {label}: não consegui ler o canal ({type(e).__name__})")
            continue
        if vc.get("ignore_shorts", True):
            entries = [v for v in entries if "/shorts/" not in v["url"]]
        seen = seen_map.get(cid)
        if seen is None:  # primeira vez vendo esse canal: marca tudo como visto, sem postar
            seen_map[cid] = [v["id"] for v in entries][:SEEN_LIMIT]
            vlog(f"[videos] {label}: canal registrado ({len(entries)} vídeos antigos ignorados)")
            continue
        new = sorted((v for v in entries if v["id"] not in seen), key=lambda v: v["published"] or "")
        count = 0
        for v in new:
            if _age_hours(v["published"], now) > max_age:
                seen.append(v["id"])
                continue
            if count >= MAX_POSTS_PER_CREATOR:
                break
            try:
                kind = creator_kind(api, cfg, vc, creator, role_cache)
                _post(api, vc, channel_type, render_message(vc, kind, creator, v), v, kind)
            except DiscordError as e:
                log(f"[videos] {label}: não consegui postar ({e.status}), tento na próxima")
                break
            seen.append(v["id"])
            count += 1
            posted += 1
            uid = creator.get("discord_id")
            chat.avisar(api, cfg, state, f"video_{kind}",
                        {"mencao": f"<@{uid}>" if uid else (creator.get("name") or v["author"] or "alguém"),
                         "url": v["url"], "titulo": v["title"]}, uids=[uid] if uid else [])
        seen_map[cid] = seen[-SEEN_LIMIT:]
    vlog(f"[videos] {posted} vídeos novos avisados")
