"""Quem pode usar cada comando do bot.

Sempre podem: o dono do servidor e os IDs em engajamento.json > permissoes > usuarios.
Também podem: quem tem algum dos cargos liberados para aquele comando (permissoes > comandos),
com os cargos (DTB, GER, REC...) definidos pelo ID em permissoes > cargos.
"""
from .discord_api import DiscordError


def _pc(cfg):
    return cfg.get("mensagens", {}).get("engajamento", {}).get("permissoes", {})


def pode(api, cfg, uid, comando, cache=None, extras=()):
    """True se `uid` pode usar `comando`. `cache` (dict) evita repetir consultas na mesma execução."""
    cache = {} if cache is None else cache
    uid = str(uid)
    p = _pc(cfg)
    liberados = {str(x) for x in p.get("usuarios", [])} | {str(x) for x in extras}
    if uid in liberados:
        return True
    if "dono" not in cache:
        try:
            cache["dono"] = str(api.get(f"/guilds/{cfg['guild_id']}").get("owner_id"))
        except DiscordError:
            cache["dono"] = ""
    if uid == cache["dono"]:
        return True
    cargos = p.get("cargos", {})
    ids = {cargos[n] for n in p.get("comandos", {}).get(comando, []) if cargos.get(n)}
    if not ids:
        return False
    chave = "cargos:" + uid
    if chave not in cache:
        try:
            cache[chave] = set(api.get(f"/guilds/{cfg['guild_id']}/members/{uid}").get("roles", []))
        except DiscordError:
            cache[chave] = set()
    return bool(cache[chave] & ids)
