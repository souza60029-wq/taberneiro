"""Comemoração por quantidade de membros (metas), sem marcar ninguém.

Metas: 50, 100, ... 500 e, depois, de 100 em 100. Também existe um aviso especial no membro 67.
Frases e GIFs ficam em marcos.json, com o mesmo sorteio ponderado dos avisos de nível.
Quantidade de membros = o número que o Discord mostra (inclui bots).
"""
import random

from . import avisos
from .discord_api import DiscordError
from .util import log, vlog

ESPECIAL = 67
LIMITE = 10000


def lista_marcos():
    return list(range(50, 501, 50)) + list(range(600, LIMITE + 1, 100))


def enabled(cfg):
    mc = cfg.get("mensagens", {}).get("marcos", {})
    if not (mc.get("channel_id") and mc.get("partes")):
        return "marcos.channel_id ou marcos.partes vazio"
    if not cfg.get("guild_id"):
        return "guild_id vazio"
    return None


def contar(api, cfg):
    g = api.get(f"/guilds/{cfg['guild_id']}", params={"with_counts": "true"})
    return int(g["approximate_member_count"])


def anunciar(api, cfg, state, chave_partes, valores, rng=random):
    """Posta uma comemoração (frase sorteada + GIF grande). Retorna True se saiu."""
    mc = cfg["mensagens"]["marcos"]
    st = state.setdefault("marcos", {})
    ultimo = st.setdefault("ultimos", {})
    texto, picks = avisos.montar(mc[chave_partes], valores, ultimo.get(chave_partes), rng)
    if mc.get("tag"):
        texto = f"{mc['tag']}\n{texto}"
    body = {"content": texto, "allowed_mentions": {"parse": []}}  # nunca marca ninguém
    path = f"/channels/{mc['channel_id']}/messages"
    gif_i, gif = avisos.escolher_gif(mc.get("gifs", []), st.get("ultimo_gif"), rng)
    try:
        enviado = False
        if gif:
            try:
                api.post_file(path, body, gif["nome"], gif["dados"])
                enviado = True
            except DiscordError as e:
                log(f"[marcos] não consegui anexar o GIF (HTTP {e.status}); mando só o texto")
        if not enviado:
            api.post(path, body)
    except DiscordError as e:
        log(f"[marcos] aviso não enviado: HTTP {e.status}; tento na próxima")
        return False
    except Exception as e:
        log(f"[marcos] erro ao enviar um aviso: {type(e).__name__}")
        return False
    ultimo[chave_partes] = picks
    if gif:
        st["ultimo_gif"] = gif_i
    return True


def anunciar_marco(api, cfg, state, marco, rng=random):
    return anunciar(api, cfg, state, "partes", {"marco": marco, "membros": marco}, rng)


def run(api, cfg, state, rng=random):
    st = state.setdefault("marcos", {})
    n = contar(api, cfg)
    marcos = lista_marcos()
    if "ultimo" not in st:  # primeira vez: o que já passou não é anunciado
        st["ultimo"] = max([m for m in marcos if m <= n], default=0)
        st["especial_feito"] = n >= ESPECIAL
        vlog(f"[marcos] ponto de partida: {n} membros")
        return
    novos = [m for m in marcos if st["ultimo"] < m <= n]
    if novos:
        alvo = max(novos)
        if anunciar_marco(api, cfg, state, alvo, rng):
            st["ultimo"] = alvo
    if not st.get("especial_feito") and n >= ESPECIAL:
        if n > ESPECIAL + 3:  # a contagem já passou muito: não faz sentido avisar atrasado
            st["especial_feito"] = True
        elif anunciar(api, cfg, state, "especial", {"marco": ESPECIAL, "membros": ESPECIAL}, rng):
            st["especial_feito"] = True
    vlog(f"[marcos] {n} membros, última meta {st['ultimo']}")
