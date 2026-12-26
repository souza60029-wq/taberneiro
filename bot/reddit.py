"""Avisa posts de um subreddit que citem certas palavras (ex.: xclipse), pelo feed RSS público.

Atenção: o Reddit costuma bloquear leitura sem login vinda de servidores de nuvem (como o
GitHub Actions). Se isso acontecer, o módulo só registra o aviso no log e tenta de novo depois.
"""
import datetime
import html
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from . import chat
from .discord_api import DiscordError
from .util import log, vlog

NS = {"a": "http://www.w3.org/2005/Atom"}
UA = "web:taberna-bot:1.0 (leitor de feed)"
MAX_POSTS_PER_RUN = 5
SEEN_LIMIT = 500
DEFAULT_MESSAGE = "📰 Saiu um post sobre **Xclipse** no r/{sub}:\n**{titulo}**\npor {autor}\n{url}"


def http_get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


def enabled(cfg):
    rc = cfg.get("reddit", {})
    if not rc.get("channel_id"):
        return "reddit.channel_id vazio"
    if not rc.get("keywords"):
        return "reddit.keywords vazio"
    return None


def parse_feed(xml_bytes):
    root = ET.fromstring(xml_bytes)
    out = []
    for e in root.findall("a:entry", NS):
        pid = e.findtext("a:id", namespaces=NS)
        if not pid:
            continue
        link = e.find("a:link", NS)
        body = html.unescape(e.findtext("a:content", default="", namespaces=NS) or "")
        out.append({
            "id": pid,
            "title": (e.findtext("a:title", namespaces=NS) or "").strip(),
            "url": link.get("href") if link is not None else "",
            "author": (e.findtext("a:author/a:name", namespaces=NS) or "").strip(),
            "updated": e.findtext("a:updated", namespaces=NS) or e.findtext("a:published", namespaces=NS),
            "text": re.sub(r"<[^>]+>", " ", body),
        })
    return out


def _age_hours(stamp, now):
    try:
        dt = datetime.datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except (ValueError, AttributeError):
        return 0.0
    return (now - dt).total_seconds() / 3600.0


def matches(entry, keywords):
    hay = f"{entry['title']} {entry['text']}".lower()
    return any(k.lower() in hay for k in keywords)


def feed_urls(sub, keywords):
    q = urllib.parse.quote(" OR ".join(keywords)) if keywords else ""
    urls = [f"https://www.reddit.com/r/{sub}/new/.rss?limit=100",
            f"https://www.reddit.com/r/{sub}/new.rss?limit=100",
            f"https://old.reddit.com/r/{sub}/new/.rss?limit=100"]
    if q:
        urls.append(f"https://www.reddit.com/r/{sub}/search.rss?q={q}&restrict_sr=1&sort=new&limit=100")
        urls.append(f"https://old.reddit.com/r/{sub}/search.rss?q={q}&restrict_sr=on&sort=new&limit=100")
    return urls


def run(api, cfg, state, now=None):
    rc = cfg["reddit"]
    now = now or datetime.datetime.now(datetime.timezone.utc)
    sub = rc.get("subreddit", "EmulationOnAndroid")
    entries, falhas = None, []
    for url in feed_urls(sub, rc.get("keywords", [])):  # o Reddit costuma recusar endereços/servidores; tenta variações
        try:
            entries = parse_feed(http_get(url))
            break
        except urllib.error.HTTPError as e:
            falhas.append(f"HTTP {e.code}")
        except Exception as e:
            falhas.append(type(e).__name__)
    if entries is None:
        log(f"[reddit] o Reddit recusou a leitura do feed ({', '.join(falhas)}); tento de novo na próxima")
        return
    st = state.setdefault("reddit", {})
    seen = st.get("seen")
    if seen is None:  # primeira vez: registra o que já existe, sem postar
        st["seen"] = [e["id"] for e in entries][:SEEN_LIMIT]
        vlog(f"[reddit] ponto de partida definido ({len(entries)} posts antigos ignorados)")
        return
    template = rc.get("message") or DEFAULT_MESSAGE
    max_age = rc.get("max_age_hours", 48)
    posted = 0
    for e in sorted((x for x in entries if x["id"] not in seen), key=lambda x: x["updated"] or ""):
        if matches(e, rc["keywords"]) and _age_hours(e["updated"], now) <= max_age:
            if posted >= MAX_POSTS_PER_RUN:
                break
            try:
                text = template.format(sub=sub, titulo=e["title"], autor=e["author"], url=e["url"])
            except (KeyError, IndexError, ValueError):
                text = DEFAULT_MESSAGE.format(sub=sub, titulo=e["title"], autor=e["author"], url=e["url"])
            cab = " ".join(x for x in (f"<@&{rc['ping']}>" if rc.get("ping") else "", rc.get("tag", "")) if x)
            if cab:
                text = f"{cab}\n{text}"
            try:
                api.post(f"/channels/{rc['channel_id']}/messages",
                         {"content": text,
                          "allowed_mentions": {"roles": [rc["ping"]]} if rc.get("ping") else {"parse": []}})
            except DiscordError as err:
                log(f"[reddit] não consegui postar ({err.status}), tento na próxima")
                break
            posted += 1
            chat.avisar(api, cfg, state, "reddit", {"url": e["url"], "titulo": e["title"], "autor": e["author"]})
        seen.append(e["id"])
    st["seen"] = seen[-SEEN_LIMIT:]
    vlog(f"[reddit] {posted} posts avisados")
