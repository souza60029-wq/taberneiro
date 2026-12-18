"""Avisos forçados, uma única vez: para comemorações e níveis que já aconteceram antes do bot saber.

Lê forcados.json (dados, não código). Cada item é executado uma vez e anotado no estado, então
o arquivo pode ficar como está ou ser esvaziado depois sem repetir nada.
  {"niveis": [{"id": "x", "uid": "123"}], "marcos": [{"id": "y", "valor": 50}]}
Em "niveis" o nível é o atual da pessoa (do estado do bot; se faltar, pelo cargo no servidor).
"""
from . import avisos, marcos
from .discord_api import DiscordError
from .levels import level_for_xp
from .util import log, vlog


def enabled(cfg):
    fc = cfg.get("mensagens", {}).get("forcados", {})
    if not (fc.get("niveis") or fc.get("marcos")):
        return "forcados.json vazio"
    return None


def _nivel_atual(api, cfg, state, uid):
    lc = cfg["levels"]
    u = state.get("levels", {}).get("users", {}).get(uid)
    if u:
        return max(u.get("role_level", 0), level_for_xp(u.get("xp", 0), lc["thresholds"]))
    try:
        roles = set(api.get(f"/guilds/{cfg['guild_id']}/members/{uid}").get("roles", []))
    except DiscordError:
        return 0
    return max([i + 1 for i, r in enumerate(lc["role_ids"]) if r in roles], default=0)


def run(api, cfg, state):
    fc = cfg["mensagens"]["forcados"]
    feitos = state.setdefault("forcados", [])
    for item in fc.get("niveis", []):
        if item["id"] in feitos:
            continue
        if not avisos.enabled(cfg):
            log("[forcados] aviso de nível desligado (mensagens.json); pulei")
            break
        nivel = _nivel_atual(api, cfg, state, item["uid"])
        if nivel < 2:
            log("[forcados] não achei nível 2 ou mais para uma pessoa da lista; pulei")
            feitos.append(item["id"])
            continue
        avisos.anunciar_nivel(api, cfg, state, item["uid"], nivel)  # se falhar, vai para a fila
        feitos.append(item["id"])
    if marcos.enabled(cfg) is None:
        for item in fc.get("marcos", []):
            if item["id"] in feitos:
                continue
            if marcos.anunciar_marco(api, cfg, state, item["valor"]):
                st = state.setdefault("marcos", {})
                st["ultimo"] = max(st.get("ultimo", 0), item["valor"])
                feitos.append(item["id"])
    vlog(f"[forcados] {len(feitos)} itens já feitos")
