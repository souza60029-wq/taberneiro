"""Aviso de nível: frase montada em partes com pesos, GIF aleatório e menção à pessoa.

As frases ficam em mensagens.json. Cada parte é uma lista de opções; o bot sorteia uma opção
de cada parte e junta tudo, uma por linha. Uma opção pode ter:
  "id":      nome curto, usado por outras opções para dizer que combinam com ela;
  "combina": {"id_de_uma_opcao_anterior": 3}  -> ela fica 3x mais provável quando aquela foi sorteada;
  "peso":    peso base (padrão 1).
A opção sorteada na vez anterior, em cada parte, não repete na vez seguinte.
"""
import os
import random
import re
import time

from .discord_api import DiscordError
from .util import log

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class _Seguro(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def preencher(texto, valores):
    try:
        return texto.format_map(_Seguro(valores))
    except (ValueError, IndexError, AttributeError):
        return texto


def escolher(opcoes, escolhidos, ultimo_idx, rng):
    pesos = []
    for i, op in enumerate(opcoes):
        w = float(op.get("peso", 1))
        for cid in escolhidos:
            w *= float(op.get("combina", {}).get(cid, 1))
        if i == ultimo_idx and len(opcoes) > 1:
            w = 0.0
        pesos.append(w)
    if sum(pesos) <= 0:
        pesos = [1.0] * len(opcoes)
    i = rng.choices(range(len(opcoes)), weights=pesos, k=1)[0]
    return i, opcoes[i]


def montar(partes, valores, ultimo, rng):
    linhas, ids = [], []
    picks = [None] * len(partes)
    for p, opcoes in enumerate(partes):
        if not opcoes:
            continue
        prev = ultimo[p] if ultimo and p < len(ultimo) else None
        i, op = escolher(opcoes, ids, prev, rng)
        picks[p] = i
        ids.append(op.get("id", f"p{p}o{i}"))
        linhas.append(preencher(op.get("texto", ""), valores))
    return "\n".join(linhas), picks


def escolher_gif(caminhos, ultimo, rng):
    if not caminhos:
        return None, None
    idxs = [i for i in range(len(caminhos)) if i != ultimo] or list(range(len(caminhos)))
    i = rng.choice(idxs)
    try:
        with open(os.path.join(ROOT, caminhos[i]), "rb") as f:
            dados = f.read()
    except OSError:
        log("[niveis] um GIF do aviso de nível não foi encontrado na pasta assets")
        return None, None
    return i, {"nome": re.sub(r"[^A-Za-z0-9._-]", "_", os.path.basename(caminhos[i])), "dados": dados}


def enabled(cfg):
    lv = cfg.get("mensagens", {}).get("levelup", {})
    return bool(lv.get("channel_id") and lv.get("partes"))


PENDENTE_MAX_S = 48 * 3600


def enfileirar(state, uid, nivel):
    fila = state.setdefault("avisos", {}).setdefault("pendentes", [])
    fila.append({"uid": uid, "nivel": nivel, "t": int(time.time())})


def reenviar(api, cfg, state, rng=random):
    """Tenta de novo os avisos de nível que falharam (por exemplo, falta de permissão no canal)."""
    st = state.get("avisos", {})
    fila = st.get("pendentes", [])
    if not fila:
        return
    resto = []
    for p in fila:
        if time.time() - p["t"] > PENDENTE_MAX_S:
            continue  # velho demais: desiste
        if not _enviar(api, cfg, state, p["uid"], p["nivel"], rng):
            resto.append(p)
    st["pendentes"] = resto


def anunciar_nivel(api, cfg, state, uid, nivel, rng=random):
    """Envia o aviso; se falhar, guarda na fila para tentar de novo nas próximas execuções."""
    if _enviar(api, cfg, state, uid, nivel, rng):
        return True
    enfileirar(state, uid, nivel)
    return False


def _enviar(api, cfg, state, uid, nivel, rng=random):
    try:
        return _enviar_1(api, cfg, state, uid, nivel, rng)
    except Exception as e:  # rede, arquivo, formato: nunca deixa o aviso se perder nem derruba o módulo
        log(f"[niveis] erro ao montar/enviar um aviso de nível: {type(e).__name__}")
        return False


def _enviar_1(api, cfg, state, uid, nivel, rng=random):
    lv = cfg["mensagens"]["levelup"]
    lc = cfg["levels"]
    st = state.setdefault("avisos", {})
    role_id = lc["role_ids"][nivel - 1] if 0 < nivel <= len(lc["role_ids"]) else ""
    nome = lc["names"][nivel - 1] if 0 < nivel <= len(lc["names"]) else str(nivel)
    valores = {"mencao": f"<@{uid}>", "nivel": nivel, "nome_cargo": nome,
               "cargo": f"<@&{role_id}>" if role_id else nome}
    texto, picks = montar(lv["partes"], valores, st.get("ultimo"), rng)
    if lv.get("tag"):  # etiqueta na 1ª linha: aparece na notificação
        texto = f"{lv['tag']}\n{texto}"
    # só a pessoa é notificada; o cargo aparece colorido, mas ninguém do cargo recebe aviso
    body = {"content": texto, "allowed_mentions": {"users": [uid]}}
    path = f"/channels/{lv['channel_id']}/messages"
    gif_i, gif = escolher_gif(lv.get("gifs", []), st.get("ultimo_gif"), rng)
    try:
        enviado = False
        if gif:
            try:
                api.post_file(path, body, gif["nome"], gif["dados"])
                enviado = True
            except DiscordError as e:
                log(f"[niveis] não consegui anexar o GIF (HTTP {e.status}); o bot precisa da permissão 'Anexar arquivos'")
        if not enviado:
            api.post(path, body)
    except DiscordError as e:
        log(f"[niveis] aviso de nível não enviado: HTTP {e.status}")
        return False
    st["ultimo"] = picks
    if gif:
        st["ultimo_gif"] = gif_i
    return True
