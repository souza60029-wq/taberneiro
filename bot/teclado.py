"""Teclado de emojis por comando.

O dono responde a uma mensagem que tenha GIF/imagem com:   !moji nome teclado
O bot baixa a mídia, reduz para o tamanho de emoji, guarda no repositório em
emojis/<teclado>/<nome>.gif e, na execução seguinte (depois do arquivo ir para o GitHub), posta o
link dele no tópico do fórum cujo nome é o teclado (cria o tópico se não existir).
Para usar: segure a mensagem do link, copie o texto e cole no chat.
Para remover: apague o arquivo da pasta emojis/<teclado>/ e o bot apaga a mensagem.

Precisa do "Message Content Intent" ligado no Portal de Desenvolvedores (para ler o comando).
Programas extras (Pillow e ffmpeg) são instalados sozinhos, só na primeira vez que um comando os exigir.
"""
import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

from .discord_api import DiscordError
from .levels import fetch_new
from .util import log, vlog

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXT = (".gif", ".png", ".webp", ".jpg", ".jpeg", ".mp4", ".webm")
VIDEO_EXT = (".mp4", ".webm")  # itens com som: vão como arquivo anexado, não como link
LIMITE_ARQUIVO = 256 * 1024
LIMITE_DOWNLOAD = 30 * 1024 * 1024
TIPOS_TEXTO = {0, 5}  # canais de texto e de anúncio
LIB_DIR = os.path.join(tempfile.gettempdir(), "txb_pylibs")


# ---------- utilidades ----------
def fold(s):
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c)).casefold()


def slug(s):
    return re.sub(r"[^a-z0-9_-]", "", fold(s))[:32]


def enabled(cfg):
    if not cfg.get("mensagens", {}).get("teclado", {}).get("forum_id"):
        return "teclado.forum_id vazio"
    if not cfg.get("guild_id"):
        return "guild_id vazio"
    if not os.environ.get("GITHUB_REPOSITORY"):
        return "GITHUB_REPOSITORY ausente (só funciona no GitHub Actions)"
    return None


def link(repo, branch, teclado, arquivo):
    return f"https://raw.githubusercontent.com/{repo}/{branch}/emojis/{urllib.parse.quote(teclado)}/{urllib.parse.quote(arquivo)}"


def listar(pasta):
    """{teclado: [arquivos]} das subpastas de emojis/ (arquivos soltos na raiz são ignorados)."""
    out = {}
    try:
        pastas = sorted(os.listdir(pasta))
    except OSError:
        return out
    for t in pastas:
        d = os.path.join(pasta, t)
        if not os.path.isdir(d) or slug(t) != t:
            continue
        fs = [f for f in sorted(os.listdir(d)) if f.lower().endswith(EXT) and re.fullmatch(r"[A-Za-z0-9._-]+", f)]
        if fs:
            out[t] = fs
    return out


# ---------- instalação sob demanda ----------
def _pillow():
    try:
        from PIL import Image
        return Image
    except ImportError:
        log("[teclado] instalando Pillow (só na primeira vez)")
        try:
            subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--target", LIB_DIR, "pillow"],
                           check=True, capture_output=True)
        except subprocess.CalledProcessError:
            subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--break-system-packages",
                            "--target", LIB_DIR, "pillow"], check=True)
        sys.path.insert(0, LIB_DIR)
        from PIL import Image
        return Image


def _ffmpeg():
    if shutil.which("ffmpeg"):
        return "ffmpeg"
    log("[teclado] instalando ffmpeg (só na primeira vez)")
    subprocess.run("sudo apt-get update -qq && sudo apt-get install -y -qq ffmpeg", shell=True, check=True)
    return "ffmpeg"


# ---------- download e conversão ----------
def baixar(url):
    u = urllib.parse.urlparse(url)
    if u.scheme != "https" or not u.hostname or re.fullmatch(r"[0-9.:]+", u.hostname):
        raise ValueError("endereço não permitido")
    req = urllib.request.Request(url, headers={"User-Agent": "taberna-bot/1.0"})
    with urllib.request.urlopen(req, timeout=60) as r:
        dados = r.read(LIMITE_DOWNLOAD + 1)
    if len(dados) > LIMITE_DOWNLOAD:
        raise ValueError("arquivo grande demais")
    return dados


def _e_video(dados):
    return dados[4:8] == b"ftyp" or dados[:4] == b"\x1a\x45\xdf\xa3"  # mp4/mov ou webm


def converter_imagem(dados, tamanho=64, limite=LIMITE_ARQUIVO):
    Image = _pillow()
    im = Image.open(io.BytesIO(dados))
    n = getattr(im, "n_frames", 1)
    frames = []
    for i in range(n):
        im.seek(i)
        f = im.convert("RGBA")
        f.thumbnail((tamanho, tamanho), Image.LANCZOS)
        frames.append((f, max(20, im.info.get("duration", 60))))
    if len(frames) == 1:
        buf = io.BytesIO()
        frames[0][0].save(buf, "PNG", optimize=True)
        return buf.getvalue(), "png"
    tem_alpha = any(f.getchannel("A").getextrema()[0] < 255 for f, _ in frames)
    passo = max(1, n // 100)
    while True:
        sel = frames[::passo]
        pal = [_paleta(f, tem_alpha, Image) for f, _ in sel]
        buf = io.BytesIO()
        extra = {"disposal": 2} if tem_alpha else {}
        pal[0].save(buf, "GIF", save_all=True, append_images=pal[1:], loop=0, optimize=not tem_alpha,
                    duration=[min(d * passo, 1000) for _, d in sel], **extra)
        if buf.tell() <= limite or len(sel) <= 4:
            return buf.getvalue(), "gif"
        passo += 1


def _paleta(f, tem_alpha, Image):
    """Reduz um quadro a 256 cores. Com transparência, o último índice da paleta vira 'transparente'."""
    rgb = f.convert("RGB")
    if not tem_alpha:
        return rgb.quantize(colors=128, method=Image.Quantize.MEDIANCUT)
    p = rgb.quantize(colors=255, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
    pal = (p.getpalette() or [])[:765]
    p.putpalette(pal + [0] * (768 - len(pal)))
    p.paste(255, mask=f.getchannel("A").point(lambda a: 255 if a < 128 else 0))
    p.info["transparency"] = 255
    return p


def converter_video(dados, tamanho=64, limite=LIMITE_ARQUIVO):
    ff = _ffmpeg()
    with tempfile.TemporaryDirectory() as d:
        src, dst = os.path.join(d, "in"), os.path.join(d, "out.gif")
        open(src, "wb").write(dados)
        for fps, t in ((12, tamanho), (8, tamanho), (8, int(tamanho * 0.75)), (6, int(tamanho * 0.5))):
            vf = (f"fps={fps},scale={t}:{t}:force_original_aspect_ratio=decrease:flags=lanczos,"
                  "split[a][b];[a]palettegen=max_colors=128[p];[b][p]paletteuse")
            subprocess.run([ff, "-y", "-loglevel", "error", "-t", "6", "-i", src, "-vf", vf, "-loop", "0", dst],
                           check=True, timeout=120)
            out = open(dst, "rb").read()
            if len(out) <= limite:
                break
        return out, "gif"


def converter_som(dados, tamanho=64, limite=1_500_000):
    """Mantém o som: vídeo curto (até 8 s) em MP4 pequeno, que o Discord toca no próprio chat."""
    ff = _ffmpeg()
    lado = max(tamanho * 5, 320)
    with tempfile.TemporaryDirectory() as d:
        src, dst = os.path.join(d, "in"), os.path.join(d, "out.mp4")
        open(src, "wb").write(dados)
        for lado_t, crf in ((lado, 30), (int(lado * 0.75), 34), (int(lado * 0.5), 38)):
            vf = f"scale='min({lado_t},iw)':'min({lado_t},ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
            subprocess.run([ff, "-y", "-loglevel", "error", "-t", "8", "-i", src, "-vf", vf, "-c:v", "libx264",
                            "-pix_fmt", "yuv420p", "-crf", str(crf), "-preset", "veryfast", "-c:a", "aac", "-b:a", "64k",
                            "-movflags", "+faststart", dst], check=True, timeout=180)
            out = open(dst, "rb").read()
            if len(out) <= limite:
                break
        return out, "mp4"


def converter(dados, tamanho=64):
    if _e_video(dados):
        return converter_video(dados, tamanho)
    return converter_imagem(dados, tamanho)


def achar_midia(msg):
    """URL da mídia de uma mensagem: anexo de imagem, ou vídeo/imagem de um embed (GIF do Tenor etc.)."""
    for a in msg.get("attachments", []):
        ct = a.get("content_type") or ""
        if ct.startswith("image/") or a.get("filename", "").lower().endswith(EXT):
            return a.get("url")
    for e in msg.get("embeds", []):
        for k in ("video", "image", "thumbnail"):
            if (e.get(k) or {}).get("url"):
                return e[k]["url"]
    return None


# ---------- comandos ----------
def _responder(api, msg, texto):
    try:
        api.post(f"/channels/{msg['channel_id']}/messages",
                 {"content": texto, "message_reference": {"message_id": msg["id"]},
                  "allowed_mentions": {"parse": [], "replied_user": False}})
    except DiscordError as e:
        log(f"[teclado] não consegui responder no canal (HTTP {e.status}): confira Enviar mensagens e Ler histórico do TXB nesse canal")
    except KeyError:
        pass


def _canais(api, cfg):
    tc = cfg["mensagens"]["teclado"]
    if tc.get("canais"):
        return [str(c) for c in tc["canais"]]
    rows = api.get(f"/guilds/{cfg['guild_id']}/channels")
    return [c["id"] for c in rows if c.get("type") in TIPOS_TEXTO]


def processar_comandos(api, cfg, state, pasta, baixar_fn, converter_fn, som_fn=None):
    tc = cfg["mensagens"]["teclado"]
    st = state.setdefault("moji", {})
    cursores = st.setdefault("cursores", {})
    comando = tc.get("comando", "!moji").lower()
    donos = None
    try:  # sem o "Message Content Intent" o Discord entrega as mensagens com o texto vazio
        flags = api.get("/applications/@me").get("flags", 0)
        if not flags & ((1 << 18) | (1 << 19)):
            log("[teclado] AVISO: o Message Content Intent está desligado no Portal de Desenvolvedores; "
                "o bot não consegue ler o comando !moji")
    except DiscordError:
        pass
    for ch in _canais(api, cfg):
        cur = cursores.get(ch)
        try:
            if cur is None:
                ult = api.get(f"/channels/{ch}/messages", params={"limit": 1})
                cursores[ch] = ult[0]["id"] if ult else "0"
                continue
            msgs = fetch_new(api, ch, cur)
        except DiscordError:
            continue  # sem acesso a esse canal
        if msgs:
            cursores[ch] = msgs[-1]["id"]
        for m in msgs:
            partes = (m.get("content") or "").split()
            if not partes or partes[0].lower() != comando or (m.get("author") or {}).get("bot"):
                continue
            log("[teclado] comando !moji recebido")
            if donos is None:
                g = api.get(f"/guilds/{cfg['guild_id']}")
                donos = {str(g.get("owner_id"))} | {str(x) for x in tc.get("admin_user_ids", [])}
            if m["author"]["id"] not in donos:
                log("[teclado] comando ignorado: quem mandou não é o dono do servidor nem está em admin_user_ids")
                continue
            m.setdefault("channel_id", ch)
            try:
                _um_comando(api, cfg, pasta, m, partes[1:], baixar_fn, converter_fn, som_fn)
            except Exception as e:  # um comando com problema não derruba o resto
                log(f"[teclado] erro ao executar um comando: {type(e).__name__}")


def _um_comando(api, cfg, pasta, m, args, baixar_fn, converter_fn, som_fn=None):
    nome = slug(args[0]) if args else ""
    teclado = slug(args[1]) if len(args) > 1 else "geral"
    if not nome or not teclado:
        return _responder(api, m, "Use: responda a um GIF ou imagem com `!moji nome teclado`.")
    ref = m.get("referenced_message")
    if not ref and (m.get("message_reference") or {}).get("message_id"):
        try:
            mr = m["message_reference"]
            ref = api.get(f"/channels/{mr.get('channel_id', m['channel_id'])}/messages/{mr['message_id']}")
        except DiscordError:
            ref = None
    url = achar_midia(ref or {})
    if not url:
        return _responder(api, m, "Responda a uma mensagem que tenha GIF ou imagem.")
    destino = os.path.join(pasta, teclado)
    if any(os.path.exists(os.path.join(destino, nome + e)) for e in EXT):
        return _responder(api, m, f"Já existe `{nome}` no teclado `{teclado}`. Escolha outro nome.")
    try:
        com_som = len(args) > 2 and fold(args[2]) in ("som", "audio", "video")
        conv = (som_fn or converter_som) if com_som else converter_fn
        saida, ext = conv(baixar_fn(url), cfg["mensagens"]["teclado"].get("tamanho", 64))
    except Exception as e:  # download, formato ou conversão
        log(f"[teclado] não consegui converter uma mídia: {type(e).__name__}")
        return _responder(api, m, "Não consegui converter essa mídia. Tente outra.")
    os.makedirs(destino, exist_ok=True)
    open(os.path.join(destino, f"{nome}.{ext}"), "wb").write(saida)
    _responder(api, m, f"✅ `{nome}` salvo no teclado `{teclado}`. Aparece no fórum em alguns minutos.")


# ---------- fórum ----------
def _achar_topico(api, cfg, teclado):
    forum = cfg["mensagens"]["teclado"]["forum_id"]
    lotes = []
    try:
        lotes.append(api.get(f"/guilds/{cfg['guild_id']}/threads/active").get("threads", []))
    except DiscordError:
        pass
    try:
        lotes.append(api.get(f"/channels/{forum}/threads/archived/public", params={"limit": 100}).get("threads", []))
    except DiscordError:
        pass
    for lote in lotes:
        for t in lote:
            if str(t.get("parent_id")) == str(forum) and slug(t.get("name", "")) == teclado:
                return t["id"]
    return None


def _topico(api, cfg, st, teclado):
    ids = st.setdefault("topicos", {})
    if teclado in ids:
        return ids[teclado]
    tid = _achar_topico(api, cfg, teclado)
    if not tid:
        forum = cfg["mensagens"]["teclado"]["forum_id"]
        t = api.post(f"/channels/{forum}/threads",
                     {"name": teclado.replace("-", " ").replace("_", " ").title(),
                      "auto_archive_duration": 10080,
                      "message": {"content": f"Teclado **{teclado}**: segure um link, copie o texto e cole no chat.",
                                  "allowed_mentions": {"parse": []}}})
        tid = t["id"]
    ids[teclado] = tid
    return tid


def _postar(api, cfg, st, teclado, texto, arquivo=None):
    for tentativa in (1, 2):
        tid = _topico(api, cfg, st, teclado)
        try:
            corpo = {"content": texto, "allowed_mentions": {"parse": []}}
            if arquivo:  # vídeo com som: sobe o arquivo na mensagem
                nome, dados = arquivo
                tipo = "video/webm" if nome.endswith(".webm") else "video/mp4"
                return tid, api.post_file(f"/channels/{tid}/messages", corpo, nome, dados, content_type=tipo)
            return tid, api.post(f"/channels/{tid}/messages", corpo)
        except DiscordError as e:
            st["topicos"].pop(teclado, None)
            if tentativa == 2 or e.status not in (404, 400, 403):
                raise
            try:  # tópico arquivado: reabre
                api.patch(f"/channels/{tid}", {"archived": False})
                st["topicos"][teclado] = tid
            except DiscordError:
                pass


def sincronizar(api, cfg, state, pasta, repo, branch):
    st = state.setdefault("moji", {})
    posts = st.setdefault("posts", {})
    pend = set(st.get("pendentes", []))
    arquivos = {f"{t}/{f}": (t, f) for t, fs in listar(pasta).items() for f in fs}

    for chave in [k for k in posts if k not in arquivos]:  # arquivo removido: apaga a mensagem
        item = posts.pop(chave)
        try:
            api.delete(f"/channels/{item['channel']}/messages/{item['id']}")
        except DiscordError as e:
            if e.status != 404:
                log(f"[teclado] não consegui apagar uma mensagem (HTTP {e.status})")
    for chave, (t, f) in arquivos.items():
        if chave in posts:
            continue
        if chave not in pend:  # 1ª vez que vê: só posta na próxima, depois do arquivo estar no GitHub
            pend.add(chave)
            continue
        try:
            if f.lower().endswith(VIDEO_EXT):
                with open(os.path.join(pasta, t, f), "rb") as fh:
                    tid, msg = _postar(api, cfg, st, t, f"🔊 **{os.path.splitext(f)[0]}**", (f, fh.read()))
            else:
                tid, msg = _postar(api, cfg, st, t, link(repo, branch, t, f))
        except DiscordError as e:
            log(f"[teclado] não consegui postar (HTTP {e.status}); tento na próxima")
            continue
        posts[chave] = {"id": msg["id"], "channel": tid}
        pend.discard(chave)
    st["pendentes"] = sorted(k for k in pend if k in arquivos and k not in posts)
    vlog(f"[teclado] {len(arquivos)} imagens, {len(st['pendentes'])} aguardando")


def run(api, cfg, state, pasta=None, repo=None, branch=None, baixar_fn=baixar, converter_fn=converter, som_fn=None):
    pasta = pasta or os.path.join(ROOT, "emojis")
    repo = repo or os.environ["GITHUB_REPOSITORY"]
    branch = branch or os.environ.get("TECLADO_BRANCH", "main")
    state.pop("teclado", None)  # estado da versão antiga
    processar_comandos(api, cfg, state, pasta, baixar_fn, converter_fn, som_fn)
    sincronizar(api, cfg, state, pasta, repo, branch)
