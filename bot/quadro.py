"""Quadro de levels: o bot mantém duas mensagens num canal (escada de níveis e quadro de honra)
e só as edita quando o conteúdo muda. Nenhuma mensagem nova é criada a cada execução."""
import hashlib
import math
import re

from .discord_api import DiscordError
from .util import vlog

def _nome(uid, nomes):
    """Nome em texto: a menção mostra 'usuário desconhecido' quando o app não conhece a pessoa."""
    n = (nomes or {}).get(uid)
    if not n:
        return f"<@{uid}>"
    return re.sub(r"([\\*_~`|>#@:\[\]()])", r"\\\1", n)[:40]


MEDALHAS = ["🥇", "🥈", "🥉"]


def _ordem_id(uid):
    """Desempate estável entre quem tem o mesmo XP (o ID mais antigo primeiro)."""
    return (0, int(uid)) if str(uid).isdigit() else (1, str(uid))


def enabled(cfg):
    if not cfg.get("mensagens", {}).get("quadro", {}).get("channel_id"):
        return "quadro.channel_id vazio"
    lc = cfg.get("levels", {})
    if not lc.get("thresholds") or len(lc.get("names", [])) != len(lc["thresholds"]):
        return "levels.thresholds e levels.names precisam ter o mesmo tamanho"
    return None


def _fmt(n):
    return f"{int(n):,}".replace(",", ".")


def escada(cfg):
    lc = cfg["levels"]
    lo, hi = lc.get("xp_per_message", [15, 25])
    media = ((lo + hi) / 2) or 1
    linhas = ["🪜 **Escada da Taberna**",
              f"Converse nos canais de bate-papo e suba de nível. Cada mensagem vale {lo} a {hi} XP, "
              f"no máximo 1 vez a cada {lc.get('cooldown_seconds', 60)} segundos. Os cargos são só cosméticos.",
              ""]
    ids = lc.get("role_ids", [])
    for i, (xp, nome) in enumerate(zip(lc["thresholds"], lc["names"])):
        role = ids[i] if i < len(ids) and ids[i] else ""
        cargo = f"<@&{role}>" if role else f"**{nome}**"
        fim = "ao entrar" if xp <= 0 else f"{_fmt(xp)} XP (~{math.ceil(xp / media)} mensagens)"
        linhas.append(f"`{i + 1:>2}` {cargo} — {fim}")
    return "\n".join(linhas)


def topo(cfg, state, shared=None):
    n = cfg["mensagens"]["quadro"].get("top", 10)
    lc = cfg["levels"]
    nomes = (shared or {}).get("member_names")
    presentes = (shared or {}).get("member_ids")  # quem saiu do servidor some do quadro
    linhas_xp = [(u.get("xp", 0), uid, u) for uid, u in state.get("levels", {}).get("users", {}).items()
                 if u.get("xp", 0) > 0 and (presentes is None or uid in presentes)]
    linhas_xp.sort(key=lambda r: (-r[0], int(r[1])))
    linhas = ["🏆 **Quadro de honra**", ""]
    if not linhas_xp:
        linhas.append("Ninguém subiu ainda. Seja o primeiro hóspede a brilhar!")
    for pos, (xp, uid, u) in enumerate(linhas_xp[:n]):
        marca = MEDALHAS[pos] if pos < 3 else f"`{pos + 1:>2}`"
        lvl = u.get("role_level", 0)
        nome = lc["names"][lvl - 1] if 0 < lvl <= len(lc["names"]) else "—"
        linhas.append(f"{marca} {_nome(uid, nomes)} — **{nome}** · {_fmt(xp)} XP")
    return "\n".join(linhas)


def _sync(api, channel, slot, content):
    h = hashlib.sha1(content.encode("utf-8")).hexdigest()
    mesmo_canal = slot.get("channel") == channel and slot.get("id")
    payload = {"content": content, "allowed_mentions": {"parse": []}}
    if mesmo_canal:
        try:
            if slot.get("hash") == h:
                api.get(f"/channels/{channel}/messages/{slot['id']}")  # ainda existe?
                return False
            api.patch(f"/channels/{channel}/messages/{slot['id']}", payload)
            slot["hash"] = h
            return True
        except DiscordError as e:
            if e.status != 404:
                raise  # 404 = apagaram a mensagem: posta de novo abaixo
    msg = api.post(f"/channels/{channel}/messages", payload)
    slot.update(channel=channel, id=msg["id"], hash=h)
    return True


def run(api, cfg, state, shared=None):
    ch = cfg["mensagens"]["quadro"]["channel_id"]
    st = state.setdefault("quadro", {})
    a = _sync(api, ch, st.setdefault("escada", {}), escada(cfg))
    b = _sync(api, ch, st.setdefault("topo", {}), topo(cfg, state, shared))
    vlog(f"[quadro] escada {'atualizada' if a else 'igual'}, quadro de honra {'atualizado' if b else 'igual'}")
