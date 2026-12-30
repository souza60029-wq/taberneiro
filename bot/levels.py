"""Níveis por conversa.

Lê só o ID do autor e o horário de cada mensagem (o texto nunca é usado nem
guardado). Funciona por consulta periódica à API REST, sem ficar conectado.
"""
import random

from . import avisos, engajamento
from .discord_api import DiscordError
from .util import log, snowflake_ts, vlog

MSG_TYPES = {0, 19}  # mensagem normal e resposta


def level_for_xp(xp, thresholds):
    lvl = 0
    for i, t in enumerate(thresholds):
        if xp >= t:
            lvl = i + 1
    return lvl


def enabled(cfg):
    lc = cfg.get("levels", {})
    if not cfg.get("guild_id"):
        return "guild_id vazio"
    if not lc.get("xp_channel_ids"):
        return "levels.xp_channel_ids vazio"
    if not any(lc.get("role_ids", [])):
        return "levels.role_ids vazio"
    n = len(lc.get("thresholds", []))
    if not (n == len(lc.get("names", [])) == len(lc.get("role_ids", []))):
        return "thresholds, names e role_ids precisam ter o mesmo tamanho"
    return None


def fetch_new(api, channel_id, cursor):
    msgs, after = [], cursor
    while True:
        batch = api.get(f"/channels/{channel_id}/messages", params={"limit": 100, "after": after})
        if not batch:
            break
        batch = sorted(batch, key=lambda m: int(m["id"]))
        msgs.extend(batch)
        after = batch[-1]["id"]
        if len(batch) < 100 or len(msgs) >= 3000:
            break
    return msgs


def sync_roles(api, guild, uid, role_ids, level):
    """Dá o cargo do nível e tira os outros cargos de nível. Retorna 'left' se saiu do servidor."""
    target = role_ids[level - 1] if level >= 1 else ""
    try:
        member = api.get(f"/guilds/{guild}/members/{uid}")
    except DiscordError as e:
        if e.status == 404:
            return "left"
        raise
    have = set(member.get("roles", []))
    level_roles = {r for r in role_ids if r}
    if target and target not in have:
        api.put(f"/guilds/{guild}/members/{uid}/roles/{target}", reason="Nível por conversa")
    for r in sorted((have & level_roles) - {target}):
        api.delete(f"/guilds/{guild}/members/{uid}/roles/{r}", reason="Nível por conversa")
    return "ok"


def run(api, cfg, state, history, rng=random):
    lc = cfg["levels"]
    guild = cfg["guild_id"]
    thresholds, names, role_ids = lc["thresholds"], lc["names"], lc["role_ids"]
    lo, hi = lc.get("xp_per_message", [15, 25])
    cooldown = lc.get("cooldown_seconds", 60)
    ignore = set(lc.get("ignore_user_ids", []))

    st = state.setdefault("levels", {"cursors": {}, "users": {}})
    users = st.setdefault("users", {})
    cursors = st.setdefault("cursors", {})

    if avisos.enabled(cfg):
        avisos.reenviar(api, cfg, state)  # avisos que falharam antes
    batch = []
    for ch in lc["xp_channel_ids"]:
        cur = cursors.get(ch)
        if cur is None:
            latest = api.get(f"/channels/{ch}/messages", params={"limit": 1})
            cursors[ch] = latest[0]["id"] if latest else "0"
            vlog("[niveis] ponto de partida definido (mensagens antigas não contam)")
            continue
        msgs = fetch_new(api, ch, cur)
        if msgs:
            cursors[ch] = msgs[-1]["id"]
            batch.extend(msgs)
    batch.sort(key=lambda m: int(m["id"]))

    touched = []
    for m in batch:
        a = m.get("author") or {}
        if a.get("bot") or m.get("webhook_id") or m.get("type") not in MSG_TYPES:
            continue
        uid = a.get("id")
        if not uid or uid in ignore:
            continue
        if history.has(uid):  # só quem já tem ocorrência de moderação tem nomes atualizados
            history.add_names(uid, a.get("username"), a.get("global_name"), None)
        u = users.setdefault(uid, {"xp": 0, "role_level": 0, "last_xp_ts": 0})
        ts = snowflake_ts(m["id"])
        if ts - u["last_xp_ts"] < cooldown:
            continue
        u["last_xp_ts"] = ts
        ganho = rng.randint(lo, hi)
        mult = engajamento.multiplicador(cfg, ts)  # XP em dobro no fim de semana
        if mult != 1:
            ganho = int(round(ganho * mult))
        u["xp"] += ganho
        engajamento.registrar(cfg, state, uid, ganho, ts)  # soma na semana (destaque semanal)
        if uid not in touched:
            touched.append(uid)

    announce_ch = lc.get("levelup_channel_id") or lc["xp_channel_ids"][0]
    template = lc.get("levelup_message", "🍺 <@{id}> subiu para **{nome}**!")
    changed = 0
    for uid in touched:
        u = users[uid]
        lvl = level_for_xp(u["xp"], thresholds)
        if lvl == u["role_level"]:
            continue
        try:
            res = sync_roles(api, guild, uid, role_ids, lvl)
        except DiscordError as e:
            log(f"[niveis] não consegui ajustar um cargo: HTTP {e.status}")
            continue
        if res == "left":
            continue
        prev, u["role_level"] = u["role_level"], lvl
        changed += 1
        if lvl >= 2 and lvl > prev:  # o nível 1 é só o ponto de partida: sem aviso
            if avisos.enabled(cfg):
                avisos.anunciar_nivel(api, cfg, state, uid, lvl)
            else:  # sem mensagens.json: aviso simples do config.json
                try:
                    api.post(f"/channels/{announce_ch}/messages",
                             {"content": template.format(id=uid, nome=names[lvl - 1], nivel=lvl),
                              "allowed_mentions": {"parse": []}})
                except DiscordError as e:
                    log(f"[niveis] aviso de nível não enviado: HTTP {e.status}")
    vlog(f"[niveis] {len(batch)} mensagens lidas, {len(touched)} pessoas ganharam XP, {changed} cargos ajustados")
