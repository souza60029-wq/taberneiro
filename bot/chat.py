"""Avisos curtinhos no chat principal, no estilo da Taberna, depois de um vídeo, post do Reddit
ou versão nova. Textos e canal em chat.json. Uma opção sorteada por aviso, sem repetir a anterior.
Nunca derruba o módulo que chamou: falha só vira uma linha de log."""
import random

from . import avisos
from .discord_api import DiscordError
from .util import log


def avisar(api, cfg, state, tipo, valores, uids=(), rng=random):
    ch = cfg.get("mensagens", {}).get("chat", {})
    opcoes = ch.get(tipo)
    if not ch.get("channel_id") or not opcoes:
        return False
    try:
        ultimo = state.setdefault("chat", {})
        i, op = avisos.escolher(opcoes, [], ultimo.get(tipo), rng)
        texto = avisos.preencher(op["texto"], valores)
        am = {"users": [str(u) for u in uids]} if uids else {"parse": []}
        api.post(f"/channels/{ch['channel_id']}/messages", {"content": texto, "allowed_mentions": am})
        ultimo[tipo] = i
        return True
    except DiscordError as e:
        log(f"[chat] não consegui postar no chat (HTTP {e.status}); confira as permissões do TXB nesse canal")
    except Exception as e:
        log(f"[chat] erro ao postar no chat: {type(e).__name__}")
    return False
