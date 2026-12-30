"""XP em dobro nos fins de semana e destaques da semana.

Tudo é configurado em engajamento.json. Os horários seguem o fuso de Brasília (fuso_horas).
- XP dobrado: vale pelo dia da semana em que a mensagem foi enviada (padrão: sexta e sábado,
  ou seja, de sexta 00:00 até domingo 00:00). O bot avisa quando começa e quando termina.
- Semana: vai de domingo 00:00 a domingo 00:00. O XP de cada pessoa é somado em state["semana"];
  na segunda ao meio-dia (36 h depois do fechamento) o bot anuncia os 3 que mais ganharam XP.
"""
import datetime
import random
import time

from . import avisos
from .discord_api import DiscordError
from .quadro import MEDALHAS, _fmt, _ordem_id
from .util import log, vlog

DIAS = {"seg": 0, "ter": 1, "qua": 2, "qui": 3, "sex": 4, "sab": 5, "dom": 6}
FECHADAS_MAX = 4


def _eng(cfg):
    return cfg.get("mensagens", {}).get("engajamento", {})


def _dt(cfg, ts):
    tz = datetime.timezone(datetime.timedelta(hours=float(_eng(cfg).get("fuso_horas", -3))))
    return datetime.datetime.fromtimestamp(ts, tz)


def multiplicador(cfg, ts):
    """Quanto vale o XP de uma mensagem enviada em `ts` (1 = normal)."""
    xd = _eng(cfg).get("xp_dobrado", {})
    if not xd.get("ativo"):
        return 1
    dias = {DIAS[d] for d in xd.get("dias", []) if d in DIAS}
    if _dt(cfg, ts).weekday() in dias:
        return max(1.0, float(xd.get("multiplicador", 2)))
    return 1


def semana_id(cfg, ts):
    """Data (AAAA-MM-DD) do domingo que abriu a semana de `ts`."""
    d = _dt(cfg, ts)
    domingo = d.date() - datetime.timedelta(days=(d.weekday() + 1) % 7)
    return domingo.isoformat()


def _inicio_ts(cfg, sid):
    d = datetime.date.fromisoformat(sid)
    return datetime.datetime.combine(d, datetime.time(0), _dt(cfg, 0).tzinfo).timestamp()


def _alinhar(st, atual):
    """Se a semana mudou, fecha a anterior (só guarda se alguém ganhou XP)."""
    if st.get("id") is None:
        st["id"], st["xp"] = atual, {}
        return
    if atual > st["id"]:
        if st.get("xp"):
            fechadas = st.setdefault("fechadas", [])
            fechadas.append({"id": st["id"], "xp": st["xp"], "anunciada": False})
            del fechadas[:-FECHADAS_MAX]
        st["id"], st["xp"] = atual, {}


def registrar(cfg, state, uid, ganho, ts):
    """Soma o XP ganho na semana da mensagem. Não faz nada se a semana estiver desligada."""
    if not _eng(cfg).get("semana", {}).get("ativo"):
        return
    st = state.setdefault("semana", {})
    _alinhar(st, semana_id(cfg, ts))
    st["xp"][uid] = st["xp"].get(uid, 0) + ganho


def enabled(cfg):
    e = _eng(cfg)
    if not e:
        return "engajamento.json vazio"
    xd, sc = e.get("xp_dobrado", {}), e.get("semana", {})
    if not ((xd.get("ativo") and e.get("canal_avisos")) or (sc.get("ativo") and sc.get("canais"))):
        return "nada ativo em engajamento.json"
    return None


def _postar(api, state, canal, opcoes, tag, chave, valores, rng, uids=(), extra=""):
    """Posta "tag + frase sorteada" (sem repetir a anterior). Retorna True se foi enviada."""
    if not canal or not opcoes:
        return False
    try:
        ult = state.setdefault("engajamento", {}).setdefault("ultimo", {})
        i, op = avisos.escolher(opcoes, [], ult.get(chave), rng)
        linhas = ([tag] if tag else []) + [avisos.preencher(op["texto"], valores)]
        texto = "\n".join(linhas) + (("\n\n" + extra) if extra else "")
        am = {"users": [str(u) for u in uids]} if uids else {"parse": []}
        api.post(f"/channels/{canal}/messages", {"content": texto[:2000], "allowed_mentions": am})
        ult[chave] = i
        return True
    except DiscordError as e:
        log(f"[engajamento] não consegui postar (HTTP {e.status}); confira as permissões do TXB nesse canal")
    except Exception as e:
        log(f"[engajamento] erro ao postar: {type(e).__name__}")
    return False


def _xp_dobrado(api, cfg, state, now, rng):
    e = _eng(cfg)
    xd = e.get("xp_dobrado", {})
    canal = e.get("canal_avisos")
    if not xd.get("ativo") or not canal:
        return
    st = state.setdefault("engajamento", {})
    dentro = multiplicador(cfg, now) > 1
    valores = {"ate": xd.get("ate", "domingo 00h")}
    if dentro and not st.get("xp2_aberto"):
        if _postar(api, state, canal, xd.get("inicio"), xd.get("tag"), "xp2_inicio", valores, rng):
            st["xp2_aberto"], st["xp2_ts"] = True, now
    elif not dentro and st.get("xp2_aberto"):
        if now - st.get("xp2_ts", now) > 4 * 86400:  # fim perdido há muito tempo: não anuncia
            st["xp2_aberto"] = False
        elif _postar(api, state, canal, xd.get("fim"), xd.get("tag"), "xp2_fim", valores, rng):
            st["xp2_aberto"] = False


def _ranking_semana(w, presentes):
    linhas = [(xp, uid) for uid, xp in w["xp"].items() if xp > 0 and (presentes is None or uid in presentes)]
    linhas.sort(key=lambda r: (-r[0], _ordem_id(r[1])))
    return linhas


def _trocar_destaque(api, cfg, st, vencedor):
    """Cargo opcional de "Destaque da Semana": passa da pessoa anterior para a vencedora."""
    role = _eng(cfg).get("semana", {}).get("cargo_destaque_id")
    if not role:
        return
    guild = cfg["guild_id"]
    try:
        for uid in st.get("destaque", []):
            if uid != vencedor:
                try:
                    api.delete(f"/guilds/{guild}/members/{uid}/roles/{role}", reason="Fim da semana")
                except DiscordError as e:
                    if e.status != 404:
                        raise
        api.put(f"/guilds/{guild}/members/{vencedor}/roles/{role}", reason="Destaque da semana")
        st["destaque"] = [vencedor]
    except DiscordError as e:
        log(f"[engajamento] não consegui trocar o cargo de destaque (HTTP {e.status}); o cargo do TXB está acima dele?")


def _anunciar_semana(api, cfg, state, w, shared, rng):
    sc = _eng(cfg)["semana"]
    presentes = (shared or {}).get("member_ids")
    nomes = (shared or {}).get("member_names")
    top = _ranking_semana(w, presentes)[:3]
    if not top:
        return True  # ninguém para destacar (todos saíram): nada a anunciar
    linhas = [f"{MEDALHAS[i]} <@{uid}> — {_fmt(xp)} XP" for i, (xp, uid) in enumerate(top)]
    ok = False
    for canal in sc["canais"]:
        if _postar(api, state, canal, sc.get("frases"), sc.get("tag"), "semana", {}, rng,
                   uids=[uid for _, uid in top], extra="\n".join(linhas)):
            ok = True
    if ok:
        _trocar_destaque(api, cfg, state.setdefault("semana", {}), top[0][1])
    return ok


def _semana(api, cfg, state, now, shared, rng):
    sc = _eng(cfg).get("semana", {})
    if not sc.get("ativo") or not sc.get("canais"):
        return
    st = state.setdefault("semana", {})
    _alinhar(st, semana_id(cfg, now))
    espera = float(sc.get("anuncio_apos_horas", 36)) * 3600
    for w in st.get("fechadas", []):
        if w.get("anunciada"):
            continue
        fim = _inicio_ts(cfg, w["id"]) + 7 * 86400
        if now < fim + espera:
            continue
        if now > fim + espera + 3 * 86400:  # velho demais: não anuncia de surpresa
            w["anunciada"] = True
            continue
        if _anunciar_semana(api, cfg, state, w, shared, rng):
            w["anunciada"] = True


def run(api, cfg, state, shared=None, now=None, rng=random):
    now = time.time() if now is None else now
    _xp_dobrado(api, cfg, state, now, rng)
    _semana(api, cfg, state, now, shared, rng)
    vlog("[engajamento] conferido")
