"""Histórico de ban e mute (timeout) a partir do registro de auditoria do Discord.

Guarda só: ID, nomes vistos (@usuário, nome de exibição, apelido), tipo da ação,
motivo, quem aplicou e data. O bot NÃO bane de novo ninguém: é só histórico.
"""
import datetime

from .discord_api import DiscordError
from .util import log, snowflake_iso, vlog

ACTION_BAN, ACTION_UNBAN, ACTION_MEMBER_UPDATE = 22, 23, 24
TITLES = {"ban": ("🔨 Banimento", 0x9B2D30),
          "unban": ("🔓 Desbanimento", 0x6E8B3D),
          "timeout": ("🔇 Mute (timeout)", 0xD9782A)}


def enabled(cfg):
    if not cfg.get("guild_id"):
        return "guild_id vazio"
    if not cfg.get("modlog", {}).get("channel_id"):
        return "modlog.channel_id vazio"
    return None


def _timeout_until(entry):
    for ch in entry.get("changes", []) or []:
        if ch.get("key") == "communication_disabled_until":
            return ch.get("new_value")
    return None


def _field(name, value, inline=True):
    value = str(value) if value not in (None, "") else "—"
    return {"name": name, "value": value[:1000], "inline": inline}


def _embed(uid, event, names, aliases, total):
    title, color = TITLES[event["type"]]
    fields = [_field("ID", f"`{uid}`"),
              _field("Usuário", f"@{names['username']}" if names.get("username") else None),
              _field("Nome de exibição", names.get("global_name")),
              _field("Apelido no servidor", names.get("nick")),
              _field("Motivo", event.get("reason"), inline=False),
              _field("Por", event.get("by_name") or event.get("by"))]
    if event.get("until"):
        try:
            ts = int(datetime.datetime.fromisoformat(event["until"]).timestamp())
            fields.append(_field("Até", f"<t:{ts}:F>"))
        except ValueError:
            fields.append(_field("Até", event["until"]))
    if len(aliases) > 1:
        fields.append(_field("⚠️ Nomes já vistos neste ID", ", ".join(aliases), inline=False))
    return {"title": title, "color": color, "fields": fields,
            "footer": {"text": f"Ocorrência nº {total} deste ID"}, "timestamp": event["at"]}


def run(api, cfg, state, history):
    guild = cfg["guild_id"]
    mc = cfg["modlog"]
    data = api.get(f"/guilds/{guild}/audit-logs", params={"limit": 100})
    entries = data.get("audit_log_entries", [])
    users = {u["id"]: u for u in data.get("users", [])}
    cursor = state.get("audit_cursor")
    if cursor is None and not mc.get("backfill_on_first_run", True):
        state["audit_cursor"] = str(max((int(e["id"]) for e in entries), default=0))
        vlog("[mod] ponto de partida definido (ocorrências antigas ignoradas)")
        return
    floor = int(cursor or 0)
    new = sorted((e for e in entries if int(e["id"]) > floor), key=lambda e: int(e["id"]))
    recorded = 0
    for e in new:
        kind = {ACTION_BAN: "ban", ACTION_UNBAN: "unban"}.get(e.get("action_type"))
        until = None
        if e.get("action_type") == ACTION_MEMBER_UPDATE:
            until = _timeout_until(e)
            kind = "timeout" if until else None
        uid = e.get("target_id")
        if kind and uid:
            u = users.get(uid, {})
            nick = None
            if kind == "timeout":
                try:
                    nick = (api.get(f"/guilds/{guild}/members/{uid}") or {}).get("nick")
                except DiscordError:
                    pass
            at = snowflake_iso(e["id"])
            history.add_names(uid, u.get("username"), u.get("global_name"), nick, at)
            event = history.get_event(uid, e["id"])
            if event is None:
                mod = users.get(e.get("user_id"), {})
                event = history.add_event(uid, {
                    "type": kind, "at": at, "audit_id": e["id"], "by": e.get("user_id"),
                    "by_name": mod.get("global_name") or mod.get("username"),
                    "reason": e.get("reason"), "until": until, "posted": False})
            if not event.get("posted"):
                names = {"username": u.get("username"), "global_name": u.get("global_name"), "nick": nick}
                embed = _embed(uid, event, names, history.aliases(uid), history.event_count(uid))
                try:
                    api.post(f"/channels/{mc['channel_id']}/messages",
                             {"embeds": [embed], "allowed_mentions": {"parse": []}})
                except DiscordError as err:
                    log(f"[mod] não consegui postar a ficha ({err.status}), tento na próxima")
                    return
                event["posted"] = True
                recorded += 1
        state["audit_cursor"] = e["id"]
    if "audit_cursor" not in state:
        state["audit_cursor"] = "0"  # registro vazio: a partir de agora tudo é novo
    vlog(f"[mod] {len(new)} entradas novas no registro, {recorded} fichas postadas")
