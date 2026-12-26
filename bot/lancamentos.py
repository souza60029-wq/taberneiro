"""Avisa novas versões (releases) de projetos do GitHub: changelog + botão para a página da versão.

Só olha releases PUBLICADAS. Na primeira vez, as versões que já existem são marcadas como
vistas e não são postadas (para não encher o canal).
Se a variável GITHUB_TOKEN existir (opcional), ela é usada para ter mais limite de consultas.
"""
import json
import os
import re
import urllib.error
import urllib.request

from . import chat
from .discord_api import DiscordError
from .util import log, vlog

UA = "taberna-bot/1.0"
MAX_POR_REPO = 3
VISTOS_MAX = 30
DESC_MAX = 3500
COR = 0xFB876A


def http_json(url):
    headers = {"User-Agent": UA, "Accept": "application/vnd.github+json"}
    tok = os.environ.get("GITHUB_TOKEN")
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def enabled(cfg):
    lc = cfg.get("mensagens", {}).get("lancamentos", {})
    if not lc.get("channel_id"):
        return "lancamentos.channel_id vazio"
    if not lc.get("repos"):
        return "lancamentos.repos vazio"
    return None


def limpar(texto, limite=DESC_MAX):
    t = (texto or "").replace("\r\n", "\n")
    t = re.sub(r"<!--.*?-->", "", t, flags=re.S)
    t = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", t)       # imagens não aparecem bem
    t = re.sub(r"<[^>]+>", "", t)                     # html solto
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    if len(t) <= limite:
        return t
    corte = t[:limite]
    if "\n" in corte:
        corte = corte[:corte.rindex("\n")]
    return corte.rstrip() + "\n…"


def montar(nome, rel, etiqueta=None, ping=None):
    tag = rel.get("name") or rel.get("tag_name") or "nova versão"
    aviso = "🧪 Pré-lançamento\n\n" if rel.get("prerelease") else ""
    corpo = limpar(rel.get("body")) or "Sem changelog nesta versão."
    embed = {"title": f"🚀 {nome}: {tag}"[:256], "url": rel.get("html_url"),
             "description": aviso + corpo, "color": COR}
    if rel.get("published_at"):
        embed["timestamp"] = rel["published_at"]
    botoes = []
    if rel.get("html_url"):  # só leva à página da versão, no GitHub do desenvolvedor
        botoes.append({"type": 2, "style": 5, "label": "Ver no GitHub do desenvolvedor", "url": rel["html_url"]})
    body = {"embeds": [embed], "allowed_mentions": {"parse": []}}
    if etiqueta or ping:  # etiqueta no texto da mensagem: aparece na notificação
        cab = f"<@&{ping}> " if ping else ""
        body["content"] = f"{cab}{etiqueta or ''} · {nome}: {rel.get('name') or rel.get('tag_name') or 'nova versão'}"[:300]
    if ping:
        body["allowed_mentions"] = {"roles": [ping]}
    if botoes:
        body["components"] = [{"type": 1, "components": botoes}]
    return body


def run(api, cfg, state, fetch=http_json):
    lc = cfg["mensagens"]["lancamentos"]
    st = state.setdefault("lancamentos", {})
    canal = lc["channel_id"]
    for item in lc["repos"]:
        repo, nome = item["repo"], item.get("nome", item["repo"])
        try:
            rels = fetch(f"https://api.github.com/repos/{repo}/releases?per_page=10")
        except (urllib.error.URLError, ValueError, OSError) as e:
            log(f"[lancamentos] não consegui ler um projeto ({type(e).__name__}); tento na próxima")
            continue
        rels = [r for r in rels if not r.get("draft")]
        rels.sort(key=lambda r: r.get("published_at") or "")
        ids = [r["id"] for r in rels]
        entry = st.get(repo)
        if entry is None:
            st[repo] = {"vistos": ids[-VISTOS_MAX:]}
            vlog(f"[lancamentos] {repo}: ponto de partida ({len(ids)} versões já existentes)")
            continue
        vistos = entry["vistos"]
        novos = [r for r in rels if r["id"] not in vistos][-MAX_POR_REPO:]
        for r in rels:
            if r["id"] not in vistos and r not in novos:
                vistos.append(r["id"])  # excedente: marca como visto sem postar
        for r in novos:
            try:
                api.post(f"/channels/{canal}/messages", montar(nome, r, lc.get("tag"), lc.get("ping")))
            except DiscordError as e:
                log(f"[lancamentos] não consegui postar (HTTP {e.status}); tento na próxima")
                break
            vistos.append(r["id"])
            chat.avisar(api, cfg, state, "lancamento",
                        {"nome": nome, "versao": r.get("name") or r.get("tag_name") or "nova versão",
                         "link": f"<{r['html_url']}>" if r.get("html_url") else "", "url": r.get("html_url", "")})
        entry["vistos"] = vistos[-VISTOS_MAX:]
