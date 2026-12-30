import os
import sys

from . import (engajamento, forcados, lancamentos, levels, marcos, members, modlog, quadro, rank, reddit,
               teclado, videos)
from .discord_api import DiscordAPI
from .history import History
from .util import load_json, log, save_json, scrub

STATE_PATH = "data/state.json"
HISTORY_PATH = "data/mod_history.json"


def aplicar_atualizacoes(cfg):
    """mensagens.json -> "atualizacoes": etiquetas por tipo e, se houver channel_id, um canal único
    para lançamentos, conteúdo (vídeos e Reddit) e level up."""
    at = cfg["mensagens"].get("atualizacoes", {})
    tags, canal = at.get("tags", {}), at.get("channel_id")
    canais, pings = at.get("canais", {}), at.get("pings", {})
    alvos = {"lancamento": cfg["mensagens"]["lancamentos"], "conteudo": cfg.get("videos", {}),
             "conteudo_reddit": cfg.get("reddit", {}), "levelup": cfg["mensagens"].get("levelup", {})}
    for nome, alvo in alvos.items():
        tipo = nome.split("_")[0]
        if tags.get(tipo):
            alvo["tag"] = tags[tipo]
        if canal:
            alvo["channel_id"] = canal
        if canais.get(tipo):  # canal próprio para esse tipo (vale mais que o canal único)
            alvo["channel_id"] = canais[tipo]
        if pings.get(tipo):  # cargo que recebe notificação
            alvo["ping"] = pings[tipo]
    for nome in at.get("desligados", []):  # módulos desligados sem mexer no config.json
        alvo = {"reddit": cfg.get("reddit"), "videos": cfg.get("videos"),
                "lancamentos": cfg["mensagens"].get("lancamentos"),
                "quadro": cfg["mensagens"].get("quadro")}.get(nome)
        if alvo is not None:
            alvo["channel_id"] = ""


def aplicar_engajamento(cfg):
    """engajamento.json -> "niveis_thresholds": novos valores de XP por nível, sem mexer no config.json.
    Só vale se tiver o mesmo tamanho da lista de nomes (senão o módulo de níveis desligaria)."""
    novos = cfg["mensagens"].get("engajamento", {}).get("niveis_thresholds")
    lc = cfg.get("levels", {})
    if novos and len(novos) == len(lc.get("names", [])):
        lc["thresholds"] = list(novos)


def main():
    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        sys.exit("Falta o segredo DISCORD_TOKEN (Settings > Secrets and variables > Actions).")
    cfg = load_json("config.json")
    cfg["mensagens"] = load_json("mensagens.json", {})  # textos, GIFs e canais dos avisos
    cfg["mensagens"]["lancamentos"] = load_json("lancamentos.json", {})
    cfg["mensagens"]["teclado"] = load_json("teclado.json", {})
    cfg["mensagens"]["marcos"] = load_json("marcos.json", {})
    cfg["mensagens"]["chat"] = load_json("chat.json", {})
    cfg["mensagens"]["forcados"] = load_json("forcados.json", {})
    cfg["mensagens"]["atualizacoes"] = load_json("atualizacoes.json", {})
    cfg["mensagens"]["engajamento"] = load_json("engajamento.json", {})
    aplicar_atualizacoes(cfg)
    aplicar_engajamento(cfg)
    shared = {}  # dados passados entre módulos na mesma execução (não são salvos)
    state = load_json(STATE_PATH, {})
    history = History(load_json(HISTORY_PATH, {}))
    api = DiscordAPI(token)

    steps = [
        ("membros", members.enabled, lambda: members.run(api, cfg, state, shared)),
        ("mod", modlog.enabled, lambda: modlog.run(api, cfg, state, history)),
        ("niveis", levels.enabled, lambda: levels.run(api, cfg, state, history)),
        ("engajamento", engajamento.enabled, lambda: engajamento.run(api, cfg, state, shared)),
        ("rank", rank.enabled, lambda: rank.run(api, cfg, state, shared)),
        ("forcados", forcados.enabled, lambda: forcados.run(api, cfg, state)),
        ("marcos", marcos.enabled, lambda: marcos.run(api, cfg, state)),
        ("videos", videos.enabled, lambda: videos.run(api, cfg, state)),
        ("reddit", reddit.enabled, lambda: reddit.run(api, cfg, state)),
        ("lancamentos", lancamentos.enabled, lambda: lancamentos.run(api, cfg, state)),
        ("teclado", teclado.enabled, lambda: teclado.run(api, cfg, state)),
        ("quadro", quadro.enabled, lambda: quadro.run(api, cfg, state, shared)),
    ]
    failed = False
    for name, check, run in steps:
        reason = check(cfg)
        if reason:
            log(f"[{name}] desligado: {reason}")
            continue
        try:
            run()
        except Exception as e:  # um módulo com erro não impede os outros
            failed = True
            log(f"[{name}] erro: {type(e).__name__}: {scrub(e)}")
        finally:
            save_json(STATE_PATH, state)
            save_json(HISTORY_PATH, history.data)
    if failed:
        sys.exit(1)
