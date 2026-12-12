"""Teclado de emojis: o bot posta, num canal, o link de cada imagem da pasta emojis/.

Cada arquivo vira uma mensagem só com o link (o Discord mostra a imagem). Para usar, segure a
mensagem, copie o texto e cole no chat. Para adicionar: coloque a imagem (já pequena) em emojis/.
Para remover: apague o arquivo da pasta e o bot apaga a mensagem.
Só funciona dentro do GitHub Actions (usa GITHUB_REPOSITORY para montar o link).
"""
import os
import re
import urllib.parse

from .discord_api import DiscordError
from .util import log, vlog

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT = (".gif", ".png", ".webp", ".jpg", ".jpeg")
NOME_OK = re.compile(r"[A-Za-z0-9._-]+")


def enabled(cfg):
    if not cfg.get("mensagens", {}).get("teclado", {}).get("channel_id"):
        return "teclado.channel_id vazio"
    if not os.environ.get("GITHUB_REPOSITORY"):
        return "GITHUB_REPOSITORY ausente (só funciona no GitHub Actions)"
    return None


def listar(pasta):
    try:
        nomes = sorted(os.listdir(pasta))
    except OSError:
        return []
    return [n for n in nomes if n.lower().endswith(EXT) and NOME_OK.fullmatch(n)]


def link(repo, branch, nome):
    return f"https://raw.githubusercontent.com/{repo}/{branch}/emojis/{urllib.parse.quote(nome)}"


def run(api, cfg, state, pasta=None, repo=None, branch=None):
    canal = cfg["mensagens"]["teclado"]["channel_id"]
    pasta = pasta or os.path.join(ROOT, "emojis")
    repo = repo or os.environ["GITHUB_REPOSITORY"]
    branch = branch or os.environ.get("TECLADO_BRANCH", "main")
    st = state.setdefault("teclado", {})
    arquivos = listar(pasta)

    for nome in [n for n in st if n not in arquivos]:  # arquivo removido: apaga a mensagem
        item = st.pop(nome)
        try:
            api.delete(f"/channels/{item['channel']}/messages/{item['id']}")
        except DiscordError as e:
            if e.status != 404:
                log(f"[teclado] não consegui apagar uma mensagem (HTTP {e.status})")
    for nome in arquivos:
        item = st.get(nome)
        if item and item.get("channel") == canal:
            continue
        try:
            msg = api.post(f"/channels/{canal}/messages",
                           {"content": link(repo, branch, nome), "allowed_mentions": {"parse": []}})
        except DiscordError as e:
            log(f"[teclado] não consegui postar (HTTP {e.status}); tento na próxima")
            break
        st[nome] = {"id": msg["id"], "channel": canal}
    vlog(f"[teclado] {len(arquivos)} imagens na pasta")
