"""Comando !rank: qualquer pessoa pede e o bot responde (marcando quem pediu) com o top 10
e a posição de quem pediu. A resposta é apagada depois de um tempo (padrão: 1 h).

Funciona por consulta periódica, então a resposta chega na próxima execução (até ~5 min).
Precisa do "Message Content Intent" ligado, como o !moji. Config em engajamento.json > rank.
"""
import time

from . import levels
from .discord_api import DiscordError
from .quadro import MEDALHAS, _fmt, _nome, _ordem_id
from .util import log, vlog

MAX_RESPOSTAS_POR_EXECUCAO = 5


def _rc(cfg):
    return cfg.get("mensagens", {}).get("engajamento", {}).get("rank", {})


def enabled(cfg):
    rc = _rc(cfg)
    if not rc.get("ativo"):
        return "rank desligado em engajamento.json"
    if not rc.get("canais"):
        return "rank.canais vazio"
    if not cfg.get("levels", {}).get("thresholds"):
        return "levels.thresholds vazio"
    return None


def montar(cfg, state, uid, shared=None):
    """Texto da resposta: top N + linha de quem pediu."""
    lc = cfg["levels"]
    n = _rc(cfg).get("top", 10)
    nomes = (shared or {}).get("member_names")
    presentes = (shared or {}).get("member_ids")
    users = state.get("levels", {}).get("users", {})
    ordem = [(u.get("xp", 0), x) for x, u in users.items()
             if u.get("xp", 0) > 0 and (presentes is None or x in presentes or x == uid)]
    ordem.sort(key=lambda r: (-r[0], _ordem_id(r[1])))
    linhas = [f"<@{uid}> 🏆 **Ranking da Taberna**", ""]
    if not ordem:
        linhas.append("Ninguém ganhou XP ainda. Seja o primeiro hóspede a brilhar!")
    for pos, (xp, x) in enumerate(ordem[:n]):
        marca = MEDALHAS[pos] if pos < 3 else f"`{pos + 1:>2}`"
        lvl = levels.level_for_xp(xp, lc["thresholds"])
        nome = lc["names"][lvl - 1] if 0 < lvl <= len(lc["names"]) else "—"
        linhas.append(f"{marca} {_nome(x, nomes)} — **{nome}** · {_fmt(xp)} XP")
    linhas.append("")
    meu = users.get(uid, {}).get("xp", 0)
    if meu <= 0:
        linhas.append("Você ainda não tem XP. Converse no chat para subir! 🍺")
    else:
        pos = next(i for i, (_, x) in enumerate(ordem) if x == uid) + 1
        lvl = levels.level_for_xp(meu, lc["thresholds"])
        nome = lc["names"][lvl - 1] if 0 < lvl <= len(lc["names"]) else "—"
        resto = f"faltam **{_fmt(lc['thresholds'][lvl] - meu)} XP** para **{lc['names'][lvl]}**" \
            if lvl < len(lc["thresholds"]) else "você chegou ao nível máximo 👑"
        linhas.append(f"**Você:** #{pos} · {nome} · {_fmt(meu)} XP — {resto}")
    horas = _rc(cfg).get("apagar_apos_s", 3600) / 3600
    linhas.append(f"-# Esta mensagem some em {horas:g} h.")
    return "\n".join(linhas)[:2000]


def _apagar_vencidas(api, st, now):
    ficam = []
    for item in st.get("apagar", []):
        if item["t"] > now:
            ficam.append(item)
            continue
        try:
            api.delete(f"/channels/{item['canal']}/messages/{item['msg']}")
        except DiscordError as e:
            if e.status not in (403, 404) and now - item["t"] < 86400:
                ficam.append(item)  # erro passageiro: tenta de novo na próxima
    st["apagar"] = ficam


def run(api, cfg, state, shared=None, now=None):
    now = time.time() if now is None else now
    rc = _rc(cfg)
    comandos = {c.lower() for c in rc.get("comandos", ["!rank"])}
    espera = rc.get("cooldown_s", 600)
    st = state.setdefault("rank", {})
    _apagar_vencidas(api, st, now)
    cursores = st.setdefault("cursores", {})
    ultimo = st.setdefault("ultimo", {})
    respondidas = 0
    for ch in rc["canais"]:
        try:
            cur = cursores.get(ch)
            if cur is None:  # primeira vez: comandos antigos não são respondidos
                ult = api.get(f"/channels/{ch}/messages", params={"limit": 1})
                cursores[ch] = ult[0]["id"] if ult else "0"
                continue
            msgs = levels.fetch_new(api, ch, cur)
        except DiscordError:
            log("[rank] não consegui ler um canal (o TXB tem 'Ver canal' e 'Ler histórico' nele?)")
            continue
        if msgs:
            cursores[ch] = msgs[-1]["id"]
        for m in msgs:
            a = m.get("author") or {}
            partes = (m.get("content") or "").split()
            if a.get("bot") or not partes or partes[0].lower() not in comandos:
                continue
            uid = a["id"]
            if now - ultimo.get(uid, 0) < espera or respondidas >= MAX_RESPOSTAS_POR_EXECUCAO:
                continue
            try:
                resp = api.post(f"/channels/{ch}/messages", {
                    "content": montar(cfg, state, uid, shared),
                    "message_reference": {"message_id": m["id"], "fail_if_not_exists": False},
                    "allowed_mentions": {"users": [uid]}})
            except DiscordError as e:
                log(f"[rank] não consegui responder (HTTP {e.status}); confira as permissões do TXB nesse canal")
                continue
            ultimo[uid] = now
            respondidas += 1
            st.setdefault("apagar", []).append(
                {"canal": ch, "msg": resp["id"], "t": now + rc.get("apagar_apos_s", 3600)})
    # quem não pediu há muito tempo sai do controle de espera
    for uid in [u for u, t in ultimo.items() if now - t > 86400]:
        del ultimo[uid]
    vlog(f"[rank] {respondidas} respostas, {len(st.get('apagar', []))} aguardando para apagar")
