"""Cargos básicos de quem entra: dá o cargo de membro (MMB) e o primeiro nível a todos.

Funciona por consulta periódica (sem ficar conectado), então quem entra recebe os cargos
na próxima execução. Precisa do "Server Members Intent" ligado no Developer Portal.
Não guarda nada: olha os cargos atuais de cada membro e completa o que falta.
"""
from .discord_api import DiscordError
from .util import log, vlog

MAX_GRANTS_PER_RUN = 100


def enabled(cfg):
    mc = cfg.get("members", {})
    if not cfg.get("guild_id"):
        return "guild_id vazio"
    if not mc.get("member_role_id") and not (mc.get("give_first_level_role") and _level_roles(cfg)):
        return "members.member_role_id vazio"
    return None


def _level_roles(cfg):
    return [r for r in cfg.get("levels", {}).get("role_ids", []) if r]


def list_members(api, guild):
    out, after = [], "0"
    while True:
        batch = api.get(f"/guilds/{guild}/members", params={"limit": 1000, "after": after})
        if not batch:
            break
        out.extend(batch)
        after = max(batch, key=lambda m: int(m["user"]["id"]))["user"]["id"]
        if len(batch) < 1000:
            break
    return out


def run(api, cfg, state, shared=None):
    mc = cfg["members"]
    guild = cfg["guild_id"]
    member_role = mc.get("member_role_id") or ""
    all_ids = cfg.get("levels", {}).get("role_ids", [])
    level_roles = set(_level_roles(cfg))
    give_level = bool(mc.get("give_first_level_role", True)) and bool(level_roles)
    users = state.get("levels", {}).get("users", {})

    try:
        members = list_members(api, guild)
    except DiscordError as e:
        if e.status == 403:
            raise RuntimeError("sem permissão para listar membros: ligue o 'Server Members Intent' "
                               "(Developer Portal > Bot) e confira se o bot está no servidor")
        raise

    if shared is not None:
        shared["member_ids"] = {m["user"]["id"] for m in members if m.get("user")}
        shared["member_names"] = {m["user"]["id"]: m.get("nick") or m["user"].get("global_name") or m["user"].get("username")
                                  for m in members if m.get("user")}
    grants = failures = 0
    for m in members:
        user = m.get("user") or {}
        uid = user.get("id")
        if not uid or user.get("bot"):
            continue
        have = set(m.get("roles", []))
        todo = []
        if member_role and member_role not in have:
            todo.append(member_role)
        if give_level and not (have & level_roles):
            lvl = users.get(uid, {}).get("role_level", 0) or 1  # quem já tem XP volta ao nível que merece
            role = all_ids[lvl - 1] if 0 < lvl <= len(all_ids) and all_ids[lvl - 1] else sorted(level_roles)[0]
            todo.append(role)
        for role in todo:
            if grants >= MAX_GRANTS_PER_RUN:
                break
            try:
                api.put(f"/guilds/{guild}/members/{uid}/roles/{role}", reason="Cargo de entrada")
                grants += 1
            except DiscordError as e:
                failures += 1
                log(f"[membros] não consegui dar um cargo: HTTP {e.status} (o cargo do bot está acima dos outros?)")
    vlog(f"[membros] {len(members)} membros conferidos, {grants} cargos dados, {failures} falhas")
