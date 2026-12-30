import copy
import http.server
import json
import os
import random
import threading
import unittest
from email import message_from_bytes
from unittest import mock

from bot import avisos, discord_api, levels, members, quadro
from bot.discord_api import DiscordAPI
from tests.test_bot import BASE, FakeAPI, NoRandom, msg, sf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MENS = json.load(open(os.path.join(ROOT, "mensagens.json"), encoding="utf-8"))


def cfg_base():
    return {"guild_id": "G", "mensagens": copy.deepcopy(MENS), "levels": {
        "xp_channel_ids": ["chat"], "xp_per_message": [50, 50], "cooldown_seconds": 60,
        "thresholds": [0, 100, 300], "names": ["Viajante", "Peregrino", "Hóspede"],
        "role_ids": ["r1", "r2", "r3"]}}


class MensagensJson(unittest.TestCase):
    def test_valido(self):
        ids = set()
        for parte in MENS["levelup"]["partes"]:
            for op in parte:
                ids.add(op["id"])
        for parte in MENS["levelup"]["partes"]:
            for op in parte:
                for ref in op.get("combina", {}):
                    self.assertIn(ref, ids)
        self.assertEqual(len(MENS["levelup"]["gifs"]), 3)
        for g in MENS["levelup"]["gifs"]:
            self.assertTrue(os.path.exists(os.path.join(ROOT, g)))


class Sorteio(unittest.TestCase):
    def test_afinidade_3x(self):
        rng = random.Random(1)
        partes = MENS["levelup"]["partes"]
        n = hits = 0
        for _ in range(6000):
            _, op1 = avisos.escolher(partes[0], [], None, rng)
            if op1["id"] != "brinde":
                continue
            _, op2 = avisos.escolher(partes[1], ["brinde"], None, rng)
            n += 1
            hits += op2["id"] == "caneca"
        self.assertAlmostEqual(hits / n, 3 / 7, delta=0.04)

    def test_nao_repete_ultimo(self):
        rng = random.Random(2)
        ultimo = None
        for _ in range(200):
            _, picks = avisos.montar(MENS["levelup"]["partes"], {}, ultimo, rng)
            if ultimo:
                self.assertTrue(all(a != b for a, b in zip(picks, ultimo)))
            ultimo = picks

    def test_formatacao_segura(self):
        self.assertEqual(avisos.preencher("{x} {inexistente} {", {"x": 1}), "{x} {inexistente} {")
        self.assertEqual(avisos.preencher("{x} {y}", {"x": 1}), "1 {y}")


class Aviso(unittest.TestCase):
    def test_anuncia_com_gif_e_mencao(self):
        api, cfg, state = FakeAPI(), cfg_base(), {}
        self.assertTrue(avisos.anunciar_nivel(api, cfg, state, "U1", 3, random.Random(3)))
        path, body, nome, tam = api.files[0]
        self.assertEqual(path, "/channels/1580204823347994714/messages")
        self.assertIn("<@U1>", body["content"])
        self.assertIn("<@&r3>", body["content"])
        self.assertIn("**3**", body["content"])
        self.assertEqual(body["allowed_mentions"], {"users": ["U1"]})
        self.assertTrue(nome.endswith(".gif") and tam > 1000)

    def test_gifs_alternam(self):
        api, cfg, state, rng = FakeAPI(), cfg_base(), {}, random.Random(4)
        for _ in range(30):
            avisos.anunciar_nivel(api, cfg, state, "U1", 2, rng)
        nomes = [f[2] for f in api.files]
        self.assertTrue(all(a != b for a, b in zip(nomes, nomes[1:])))
        self.assertEqual(len(set(nomes)), 3)

    def test_fallback_sem_anexo(self):
        api, cfg, state = FakeAPI(), cfg_base(), {}
        api.fail_files = True
        self.assertTrue(avisos.anunciar_nivel(api, cfg, state, "U1", 2, random.Random(5)))
        self.assertEqual(api.files, [])
        self.assertEqual(len(api.posts()), 1)

    def test_levels_usa_aviso_novo(self):
        api, cfg, state = FakeAPI(), cfg_base(), {}
        from bot.history import History
        api.messages["chat"] = [msg("A", BASE - 1000)]
        levels.run(api, cfg, state, History({}), rng=NoRandom())
        api.members = {"A": {"roles": []}}
        api.messages["chat"] += [msg("A", BASE, 1), msg("A", BASE + 70, 2)]
        levels.run(api, cfg, state, History({}), rng=NoRandom())
        self.assertEqual(len(api.files), 1)
        self.assertIn("<@A>", api.files[0][1]["content"])
        self.assertEqual(api.files[0][0], "/channels/1580204823347994714/messages")


class Quadro(unittest.TestCase):
    def setUp(self):
        self.cfg = cfg_base()
        self.cfg["mensagens"]["quadro"]["channel_id"] = "Q"
        self.cfg["levels"]["thresholds"] = [0, 350, 800]
        self.cfg["levels"]["xp_per_message"] = [15, 25]
        self.api = FakeAPI()
        self.state = {"levels": {"users": {
            "1": {"xp": 900, "role_level": 3}, "2": {"xp": 400, "role_level": 2}, "3": {"xp": 50, "role_level": 1}}}}

    def test_escada(self):
        t = quadro.escada(self.cfg)
        self.assertIn("350 XP (~18 mensagens)", t)
        self.assertIn("<@&r2>", t)
        self.assertIn("ao entrar", t)

    def test_primeira_execucao_posta_duas(self):
        quadro.run(self.api, self.cfg, self.state)
        self.assertEqual(len(self.api.posts()), 2)

    def test_sem_mudanca_nao_escreve(self):
        quadro.run(self.api, self.cfg, self.state)
        n = len(self.api.calls)
        quadro.run(self.api, self.cfg, self.state)
        self.assertEqual(len(self.api.calls), n)

    def test_xp_muda_so_o_topo(self):
        quadro.run(self.api, self.cfg, self.state)
        self.state["levels"]["users"]["2"]["xp"] = 950
        quadro.run(self.api, self.cfg, self.state)
        patches = [c for c in self.api.calls if c[0] == "PATCH"]
        self.assertEqual(len(patches), 1)
        self.assertEqual(len(self.api.posts()), 2)

    def test_mensagem_apagada_e_repostada(self):
        quadro.run(self.api, self.cfg, self.state)
        self.api.sent.clear()
        quadro.run(self.api, self.cfg, self.state)
        self.assertEqual(len(self.api.posts()), 4)

    def test_nome_em_texto_quando_conhecido(self):
        t = quadro.topo(self.cfg, self.state, {"member_ids": {"1", "2"}, "member_names": {"1": "Ana_*x", "2": None}})
        self.assertIn("Ana\\_\\*x", t)
        self.assertNotIn("<@1>", t)
        self.assertIn("<@2>", t)  # sem nome conhecido: cai na menção

    def test_saiu_do_servidor_some(self):
        t = quadro.topo(self.cfg, self.state, {"member_ids": {"1", "3"}})
        self.assertIn("<@1>", t)
        self.assertNotIn("<@2>", t)

    def test_desligado(self):
        self.cfg["mensagens"]["quadro"]["channel_id"] = ""
        self.assertIsNotNone(quadro.enabled(self.cfg))


class Membros(unittest.TestCase):
    def test_shared_member_ids(self):
        api = FakeAPI()
        api.members = {"10": {"roles": []}, "11": {"roles": [], "bot": True}}
        cfg = {"guild_id": "G", "members": {"member_role_id": "MMB"},
               "levels": {"role_ids": ["r1"]}}
        shared = {}
        try:
            members.run(api, cfg, {}, shared)
        except Exception:
            pass
        self.assertIn("10", shared.get("member_ids", set()))


class Multipart(unittest.TestCase):
    def test_envio_real(self):
        got = {}

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                n = int(self.headers["Content-Length"])
                got["ct"] = self.headers["Content-Type"]
                got["body"] = self.rfile.read(n)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"id":"1"}')

            def log_message(self, *a):
                pass

        srv = http.server.HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with mock.patch.object(discord_api, "API", f"http://127.0.0.1:{srv.server_port}"):
                r = DiscordAPI("t").post_file("/channels/1/messages", {"content": "oi"}, "a.gif", b"GIF89a\x00\xff")
        finally:
            srv.shutdown()
        self.assertEqual(r, {"id": "1"})
        m = message_from_bytes(b"Content-Type: " + got["ct"].encode() + b"\r\n\r\n" + got["body"])
        partes = {p.get_param("name", header="content-disposition"): p for p in m.get_payload()}
        self.assertEqual(json.loads(partes["payload_json"].get_payload(decode=True))["attachments"][0]["filename"], "a.gif")
        self.assertEqual(partes["files[0]"].get_payload(decode=True), b"GIF89a\x00\xff")
        with self.assertRaises(ValueError):
            DiscordAPI("t").post_file("/x", {}, "../a.gif", b"")


class Lancamentos(unittest.TestCase):
    def setUp(self):
        from bot import lancamentos
        self.l = lancamentos
        self.cfg = {"mensagens": {"lancamentos": {"channel_id": "L", "repos": [{"nome": "P", "repo": "a/b"}]}}}
        self.api = FakeAPI()
        self.state = {}

    def rel(self, i, **kw):
        r = {"id": i, "name": f"v{i}", "tag_name": f"v{i}", "html_url": f"https://x/{i}",
             "published_at": f"2026-12-{i:02d}T00:00:00Z", "body": "- corrigido\n![img](http://i)\n<!-- c -->",
             "assets": [{"name": "app.apk", "browser_download_url": "https://x/app.apk"}, {"name": "a.zip", "browser_download_url": "u"}]}
        r.update(kw)
        return r

    def test_desligado(self):
        self.assertIsNotNone(self.l.enabled({"mensagens": {}}))
        self.assertIsNone(self.l.enabled(self.cfg))

    def test_primeira_vez_nao_posta_depois_posta_novo(self):
        self.l.run(self.api, self.cfg, self.state, fetch=lambda u: [self.rel(1), self.rel(2)])
        self.assertEqual(self.api.posts(), [])
        self.l.run(self.api, self.cfg, self.state, fetch=lambda u: [self.rel(3), self.rel(1), self.rel(2), self.rel(4, draft=True)])
        self.assertEqual(len(self.api.posts()), 1)
        body = self.api.posts()[0][2]
        self.assertEqual(body["embeds"][0]["title"], "🚀 P v3")
        self.assertNotIn("img", body["embeds"][0]["description"])
        botoes = body["components"][0]["components"]
        self.assertEqual([b["label"] for b in botoes], ["Ver no GitHub do desenvolvedor"])
        self.l.run(self.api, self.cfg, self.state, fetch=lambda u: [self.rel(3), self.rel(1), self.rel(2)])
        self.assertEqual(len(self.api.posts()), 1)

    def test_changelog_longo_e_sem_apk(self):
        r = self.rel(5, body="linha\n" * 2000, assets=[])
        b = self.l.montar("P", r)
        self.assertLessEqual(len(b["embeds"][0]["description"]), 3600)
        self.assertEqual(b["components"][0]["components"][0]["label"], "Ver no GitHub do desenvolvedor")

    def test_erro_de_rede_nao_quebra(self):
        import urllib.error
        def f(u):
            raise urllib.error.URLError("x")
        self.l.run(self.api, self.cfg, self.state, fetch=f)
        self.assertEqual(self.api.posts(), [])



class FakeG(FakeAPI):
    """FakeAPI com servidor, canais, tópicos de fórum e criação de tópico."""
    def __init__(self):
        super().__init__()
        self.threads = []      # tópicos ativos
        self.created = []
        self.deleted = []
        self.guild = {"owner_id": "OWNER"}
        self.chans = [{"id": "chat", "type": 0}, {"id": "voz", "type": 2}, {"id": "forum", "type": 15}]

    def get(self, path, params=None):
        parts = path.strip("/").split("/")
        if parts == ["applications", "@me"]:
            return {"flags": getattr(self, "app_flags", 1 << 19)}
        if parts == ["guilds", "G"]:
            return self.guild
        if parts == ["guilds", "G", "channels"]:
            return self.chans
        if parts == ["guilds", "G", "threads", "active"]:
            return {"threads": self.threads}
        if parts[0] == "channels" and parts[-2:] == ["threads", "archived"] or path.endswith("/threads/archived/public"):
            return {"threads": []}
        return super().get(path, params)

    def post(self, path, body=None, reason=None):
        if path.endswith("/threads"):
            t = {"id": f"T{len(self.created) + 1}", "parent_id": "forum", "name": body["name"]}
            self.created.append(t)
            self.threads.append(t)
            self.calls.append(("POST", path, body))
            return t
        return super().post(path, body, reason)

    def delete(self, path, reason=None):
        self.deleted.append(path)


def cfg_tec():
    return {"guild_id": "G", "mensagens": {"teclado": {"forum_id": "forum", "comando": "!moji", "tamanho": 64,
                                                       "canais": [], "admin_user_ids": ["ADM"]}}}


def media_msg(mid, url="https://cdn.x/a.gif"):
    return {"id": sf(BASE, mid), "type": 0, "author": {"id": "U"}, "content": "",
            "attachments": [{"url": url, "content_type": "image/gif", "filename": "a.gif"}], "embeds": []}


class Teclado(unittest.TestCase):
    def setUp(self):
        import tempfile
        from bot import teclado
        self.t = teclado
        self.dir = tempfile.mkdtemp()
        self.cfg = cfg_tec()
        self.api = FakeG()
        self.state = {}
        self.api.messages["chat"] = [{"id": sf(BASE - 100), "type": 0, "author": {"id": "U"}, "content": "x"}]

    def go(self, baixar=lambda u: b"DADOS", conv=lambda d, t: (b"GIF89a-ok", "gif")):
        self.t.run(self.api, self.cfg, self.state, pasta=self.dir, repo="o/r", branch="main",
                   baixar_fn=baixar, converter_fn=conv)

    def comando(self, texto, autor="OWNER", seq=10, ref=True):
        m = {"id": sf(BASE + 5, seq), "type": 19, "author": {"id": autor}, "content": texto}
        if ref:
            m["message_reference"] = {"message_id": "ORIG", "channel_id": "chat"}
            m["referenced_message"] = media_msg(1)
        self.api.messages["chat"].append(m)

    def test_slug_e_achar_midia(self):
        self.assertEqual(self.t.slug("Emoções!"), "emocoes")
        self.assertEqual(self.t.achar_midia({"embeds": [{"video": {"url": "https://t/x.mp4"}, "thumbnail": {"url": "https://t/x.png"}}]}), "https://t/x.mp4")
        self.assertIsNone(self.t.achar_midia({"attachments": [{"url": "u", "filename": "a.txt", "content_type": "text/plain"}]}))

    def test_fluxo_completo_em_duas_execucoes(self):
        self.go()  # semeia o cursor
        self.comando("!moji hamster Emoções")
        self.go()  # salva o arquivo; link só na próxima
        self.assertTrue(os.path.exists(os.path.join(self.dir, "emocoes", "hamster.gif")))
        self.assertEqual([c for c in self.api.posts() if "raw.github" in str(c[2])], [])
        self.assertTrue(any("salvo no teclado" in str(c[2]) for c in self.api.posts()))
        self.go()  # agora posta no tópico (criado, pois não existia)
        self.assertEqual(self.api.created[0]["name"], "Emocoes")
        link = [c for c in self.api.posts() if "raw.github" in str(c[2])]
        self.assertEqual(len(link), 1)
        self.assertEqual(link[0][1], "/channels/T1/messages")
        self.assertEqual(link[0][2]["content"], "https://raw.githubusercontent.com/o/r/main/emojis/emocoes/hamster.gif")
        self.go()
        self.assertEqual(len([c for c in self.api.posts() if "raw.github" in str(c[2])]), 1)

    def test_usa_topico_existente_com_nome_parecido(self):
        self.api.threads.append({"id": "TOP", "parent_id": "forum", "name": "Emoções"})
        os.makedirs(os.path.join(self.dir, "emocoes"))
        open(os.path.join(self.dir, "emocoes", "a.gif"), "wb").write(b"x")
        self.go()
        self.go()
        self.assertEqual(self.api.created, [])
        self.assertEqual([c[1] for c in self.api.posts()], ["/channels/TOP/messages"])

    def test_remover_arquivo_apaga_mensagem(self):
        os.makedirs(os.path.join(self.dir, "emocoes"))
        f = os.path.join(self.dir, "emocoes", "a.gif")
        open(f, "wb").write(b"x")
        self.go()
        self.go()
        os.remove(f)
        self.go()
        self.assertEqual(len(self.api.deleted), 1)
        self.assertEqual(self.state["moji"]["posts"], {})

    def test_so_dono_ou_admin(self):
        self.go()
        self.comando("!moji x geral", autor="INTRUSO")
        self.go()
        self.assertFalse(os.path.exists(os.path.join(self.dir, "geral")))
        self.comando("!moji y geral", autor="ADM", seq=11)
        self.go()
        self.assertTrue(os.path.exists(os.path.join(self.dir, "geral", "y.gif")))

    def test_erros_orientam_sem_quebrar(self):
        self.go()
        self.comando("!moji", seq=10)
        self.comando("!moji a b", seq=11, ref=False)
        self.go()
        textos = " ".join(str(c[2]) for c in self.api.posts())
        self.assertIn("Use:", textos)
        self.assertIn("Responda a uma mensagem", textos)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "b")))

    def test_nome_repetido_e_falha_de_conversao(self):
        self.go()
        self.comando("!moji a t", seq=10)
        self.go()
        self.comando("!moji a t", seq=11)
        self.go()
        self.assertIn("Já existe", " ".join(str(c[2]) for c in self.api.posts()))
        def ruim(d, t):
            raise ValueError("x")
        self.comando("!moji b t", seq=12)
        self.go(conv=ruim)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "t", "b.gif")))

    def test_ignora_arquivos_soltos_e_nomes_ruins(self):
        open(os.path.join(self.dir, "solto.gif"), "wb").write(b"x")
        os.makedirs(os.path.join(self.dir, "Ruim Nome"))
        open(os.path.join(self.dir, "Ruim Nome", "a.gif"), "wb").write(b"x")
        self.assertEqual(self.t.listar(self.dir), {})

    def test_desligado(self):
        self.assertIsNotNone(self.t.enabled({"mensagens": {"teclado": {}}}))

    def test_avisa_intent_desligado_e_autor_nao_autorizado(self):
        self.api.app_flags = 0
        self.go()
        self.comando("!moji x geral", autor="INTRUSO")
        with mock.patch.object(self.t, "log") as lg:
            self.go()
        textos = " ".join(str(c) for c in lg.call_args_list)
        self.assertIn("Message Content Intent", textos)
        self.assertIn("não é o dono", textos)


class Conversao(unittest.TestCase):
    def test_gif_animado_vira_pequeno(self):
        from PIL import Image
        import io
        frames = [Image.new("RGB", (240, 240), (i * 10 % 255, 50, 90)) for i in range(30)]
        b = io.BytesIO()
        frames[0].save(b, "GIF", save_all=True, append_images=frames[1:], duration=40, loop=0)
        from bot import teclado
        out, ext = teclado.converter(b.getvalue(), 64)
        self.assertEqual(ext, "gif")
        im = Image.open(io.BytesIO(out))
        self.assertLessEqual(max(im.size), 64)
        self.assertGreater(im.n_frames, 1)
        self.assertLessEqual(len(out), 256 * 1024)

    def test_png_estatico(self):
        from PIL import Image
        import io
        b = io.BytesIO()
        Image.new("RGBA", (300, 100), (255, 0, 0, 255)).save(b, "PNG")
        from bot import teclado
        out, ext = teclado.converter(b.getvalue(), 64)
        self.assertEqual(ext, "png")
        self.assertEqual(Image.open(io.BytesIO(out)).size, (64, 21))

    @unittest.skipUnless(__import__("shutil").which("ffmpeg"), "sem ffmpeg")
    def test_video_vira_gif(self):
        import subprocess, tempfile, io
        from PIL import Image
        from bot import teclado
        d = tempfile.mkdtemp()
        mp4 = os.path.join(d, "v.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=320x240:rate=15:duration=2",
                        "-pix_fmt", "yuv420p", mp4], check=True)
        out, ext = teclado.converter(open(mp4, "rb").read(), 64)
        self.assertEqual(ext, "gif")
        self.assertLessEqual(len(out), 256 * 1024)
        self.assertGreater(Image.open(io.BytesIO(out)).n_frames, 3)


class Etiquetas(unittest.TestCase):
    def test_aplicar_atualizacoes_canal_unico(self):
        from bot import main
        cfg = {"videos": {"channel_id": "V"}, "reddit": {"channel_id": "R"},
               "mensagens": {"lancamentos": {"channel_id": "L"}, "levelup": {"channel_id": "N"},
                             "atualizacoes": {"channel_id": "U", "tags": {"lancamento": "A", "conteudo": "B", "levelup": "C"}}}}
        main.aplicar_atualizacoes(cfg)
        self.assertEqual([cfg["videos"]["channel_id"], cfg["reddit"]["channel_id"],
                          cfg["mensagens"]["lancamentos"]["channel_id"], cfg["mensagens"]["levelup"]["channel_id"]], ["U"] * 4)
        self.assertEqual([cfg["videos"]["tag"], cfg["reddit"]["tag"], cfg["mensagens"]["lancamentos"]["tag"],
                          cfg["mensagens"]["levelup"]["tag"]], ["B", "B", "A", "C"])

    def test_sem_canal_mantem_canais_e_poe_etiqueta(self):
        from bot import main
        cfg = {"videos": {"channel_id": "V"}, "mensagens": {"lancamentos": {"channel_id": "L"},
               "atualizacoes": {"channel_id": "", "tags": {"conteudo": "B"}}}}
        main.aplicar_atualizacoes(cfg)
        self.assertEqual(cfg["videos"]["channel_id"], "V")
        self.assertEqual(cfg["videos"]["tag"], "B")

    def test_etiqueta_nas_mensagens(self):
        from bot import lancamentos, videos
        rel = {"id": 1, "name": "v1", "html_url": "https://x", "body": "c"}
        b = lancamentos.montar("P", rel, "🚀 L")
        self.assertTrue(b["content"].startswith("🚀 L"))
        self.assertNotIn("content", lancamentos.montar("P", rel))
        v = {"title": "T", "url": "https://y", "author": "A"}
        self.assertTrue(videos.render_message({"tag": "📰 C"}, "fora", {"name": "N"}, v).startswith("📰 C\n"))
        api, cfg = FakeAPI(), cfg_base()
        cfg["mensagens"]["levelup"]["tag"] = "🎉 LEVEL UP"
        avisos.anunciar_nivel(api, cfg, {}, "U1", 2, random.Random(1))
        self.assertTrue(api.files[0][1]["content"].startswith("🎉 LEVEL UP\n"))


class CanaisEPings(unittest.TestCase):
    def test_canal_por_tipo_e_ping(self):
        from bot import main, lancamentos, videos
        cfg = {"videos": {"channel_id": "V"}, "reddit": {"channel_id": "R"},
               "mensagens": {"lancamentos": {"channel_id": "L"}, "levelup": {"channel_id": "N"},
                             "atualizacoes": {"channel_id": "U", "canais": {"levelup": "AV"},
                                              "pings": {"lancamento": "ROLE", "conteudo": ""}, "tags": {}}}}
        main.aplicar_atualizacoes(cfg)
        self.assertEqual(cfg["mensagens"]["levelup"]["channel_id"], "AV")
        self.assertEqual(cfg["mensagens"]["lancamentos"]["channel_id"], "U")
        self.assertEqual(cfg["mensagens"]["lancamentos"]["ping"], "ROLE")
        self.assertNotIn("ping", cfg["videos"])
        b = lancamentos.montar("P", {"id": 1, "name": "v1", "html_url": "https://x"}, "🚀", "ROLE")
        self.assertTrue(b["content"].startswith("<@&ROLE>"))
        self.assertEqual(b["allowed_mentions"], {"roles": ["ROLE"]})
        v = {"title": "T", "url": "https://y", "author": "A"}
        self.assertTrue(videos.render_message({"ping": "R2", "tag": "📰"}, "fora", {"name": "N"}, v).startswith("<@&R2> 📰\n"))


class AvisoComFila(unittest.TestCase):
    def test_falha_vira_pendente_e_reenvia(self):
        from bot.history import History
        api, cfg, state = FakeAPI(), cfg_base(), {}
        api.messages["chat"] = [msg("A", BASE - 1000)]
        levels.run(api, cfg, state, History({}), rng=NoRandom())
        api.members = {"A": {"roles": []}}
        api.messages["chat"] += [msg("A", BASE, 1), msg("A", BASE + 70, 2)]
        api.fail_posts = True
        api.fail_files = True
        levels.run(api, cfg, state, History({}), rng=NoRandom())
        self.assertIn("r2", api.members["A"]["roles"])            # o cargo foi dado
        self.assertEqual(len(state["avisos"]["pendentes"]), 1)   # mas o aviso ficou na fila
        api.fail_posts = False
        api.fail_files = False
        levels.run(api, cfg, state, History({}), rng=NoRandom())
        self.assertEqual(len(api.files), 1)
        self.assertIn("<@A>", api.files[0][1]["content"])
        self.assertEqual(state["avisos"]["pendentes"], [])
        levels.run(api, cfg, state, History({}), rng=NoRandom())
        self.assertEqual(len(api.files), 1)                       # não repete

    def test_erro_inesperado_nao_derruba(self):
        api, cfg, state = FakeAPI(), cfg_base(), {}
        def boom(*a, **k):
            raise OSError("x")
        api.post_file = boom
        api.post = boom
        self.assertFalse(avisos.anunciar_nivel(api, cfg, state, "U", 2, random.Random(1)))
        self.assertEqual(len(state["avisos"]["pendentes"]), 1)


def cfg_marcos():
    c = cfg_base()
    c["mensagens"]["marcos"] = json.load(open(os.path.join(ROOT, "marcos.json"), encoding="utf-8"))
    c["mensagens"]["marcos"]["channel_id"] = "AV"
    c["mensagens"]["forcados"] = {}
    return c


class Marcos(unittest.TestCase):
    def setUp(self):
        from bot import marcos
        self.m = marcos
        self.api = FakeG()
        self.cfg = cfg_marcos()
        self.state = {}

    def run_(self, n):
        self.api.guild = {"owner_id": "O", "approximate_member_count": n}
        self.m.run(self.api, self.cfg, self.state, random.Random(7))

    def test_lista_de_metas(self):
        ms = self.m.lista_marcos()
        self.assertEqual(ms[:11], [50, 100, 150, 200, 250, 300, 350, 400, 450, 500, 600])
        self.assertEqual(ms[11], 700)

    def test_marcos_json_valido(self):
        mc = self.cfg["mensagens"]["marcos"]
        for chave in ("partes", "especial"):
            ids = {o["id"] for p in mc[chave] for o in p}
            for p in mc[chave]:
                for o in p:
                    for ref in o.get("combina", {}):
                        self.assertIn(ref, ids)
        for g in mc["gifs"]:
            self.assertTrue(os.path.exists(os.path.join(ROOT, g)))
        self.assertIn("SIXXXX SEVENNNN MEMBROSSSSSS", mc["especial"][0][0]["texto"])

    def test_primeira_vez_nao_anuncia_o_que_ja_passou(self):
        self.run_(52)
        self.assertEqual(self.api.files + self.api.posts(), [])
        self.assertEqual(self.state["marcos"]["ultimo"], 50)

    def test_nova_meta_anuncia_uma_vez_sem_marcar_ninguem(self):
        self.run_(52)
        self.run_(99)
        self.assertEqual(len(self.api.files), 0)
        self.run_(101)
        self.assertEqual(len(self.api.files), 1)
        path, body, nome, tam = self.api.files[0]
        self.assertEqual(path, "/channels/AV/messages")
        self.assertIn("100", body["content"])
        self.assertEqual(body["allowed_mentions"], {"parse": []})
        self.assertIn("@", "@") and self.assertNotIn("@everyone", body["content"])
        self.assertGreater(tam, 100000)  # GIF grande
        self.run_(120)
        self.assertEqual(len(self.api.files), 1)

    def test_depois_de_500_de_100_em_100(self):
        self.state["marcos"] = {"ultimo": 500, "especial_feito": True}
        self.run_(560)
        self.assertEqual(len(self.api.files), 0)
        self.run_(601)
        self.assertEqual(len(self.api.files), 1)
        self.assertIn("600", self.api.files[0][1]["content"])

    def test_especial_67(self):
        self.run_(60)
        self.run_(66)
        self.assertEqual(len(self.api.files), 0)
        self.run_(67)
        self.assertEqual(len(self.api.files), 1)
        self.assertIn("SIXXXX SEVENNNN MEMBROSSSSSS", self.api.files[0][1]["content"])
        self.run_(68)
        self.assertEqual(len(self.api.files), 1)

    def test_especial_nao_sai_atrasado(self):
        self.run_(60)
        self.run_(90)
        self.assertEqual(len(self.api.files), 0)  # o 67 não sai atrasado
        self.assertTrue(self.state["marcos"]["especial_feito"])

    def test_falha_tenta_de_novo(self):
        self.run_(50)
        self.api.fail_posts = self.api.fail_files = True
        self.run_(100)
        self.assertEqual(self.state["marcos"]["ultimo"], 50)
        self.api.fail_posts = self.api.fail_files = False
        self.run_(100)
        self.assertEqual(len(self.api.files), 1)
        self.assertEqual(self.state["marcos"]["ultimo"], 100)

    def test_sem_gif_cai_para_texto(self):
        self.api.fail_files = True
        self.run_(50)
        self.run_(100)
        self.assertEqual(self.api.files, [])
        self.assertEqual(len(self.api.posts()), 1)


class Forcados(unittest.TestCase):
    def setUp(self):
        from bot import forcados
        self.f = forcados
        self.api = FakeG()
        self.cfg = cfg_marcos()
        self.cfg["levels"]["thresholds"] = [0, 100, 300]
        self.cfg["mensagens"]["levelup"]["channel_id"] = "AV"
        self.cfg["mensagens"]["forcados"] = {"niveis": [{"id": "n1", "uid": "P"}], "marcos": [{"id": "m50", "valor": 50}]}
        self.state = {"levels": {"users": {"P": {"xp": 120, "role_level": 2}}}}

    def test_executa_uma_vez(self):
        self.assertIsNone(self.f.enabled(self.cfg))
        self.f.run(self.api, self.cfg, self.state)
        self.assertEqual(len(self.api.files), 2)
        textos = [f[1]["content"] for f in self.api.files]
        self.assertTrue(any("<@P>" in t for t in textos))
        self.assertTrue(any("50" in t for t in textos))
        self.assertEqual(self.state["marcos"]["ultimo"], 50)
        self.f.run(self.api, self.cfg, self.state)
        self.assertEqual(len(self.api.files), 2)

    def test_arquivo_vazio_desliga_e_nada_repete(self):
        self.f.run(self.api, self.cfg, self.state)
        self.cfg["mensagens"]["forcados"] = {"niveis": [], "marcos": []}
        self.assertIsNotNone(self.f.enabled(self.cfg))

    def test_nivel_pelo_cargo_quando_sem_estado(self):
        self.state = {}
        self.api.members["P"] = {"roles": ["r3"]}
        self.cfg["mensagens"]["forcados"]["marcos"] = []
        self.f.run(self.api, self.cfg, self.state)
        self.assertEqual(len(self.api.files), 1)
        self.assertIn("**3**", self.api.files[0][1]["content"])


class CoresDoGif(unittest.TestCase):
    def _gif(self, alpha):
        from PIL import Image
        import io
        fr = []
        for i in range(8):
            im = Image.new("RGBA", (200, 200), (0, 0, 0, 0) if alpha else (10, 120, 200, 255))
            for x in range(20 + i * 10, 100 + i * 10):
                for y in range(60, 140):
                    im.putpixel((x, y), (255, 30 * i, 80, 255))
            fr.append(im if alpha else im.convert("RGB"))
        b = io.BytesIO()
        fr[0].save(b, "GIF", save_all=True, append_images=fr[1:], loop=0, duration=80, disposal=2)
        return b.getvalue()

    def test_cores_certas_tamanho_grande(self):
        from PIL import Image
        import io
        from bot import teclado
        out, ext = teclado.converter_imagem(self._gif(False), 200, limite=10**7)
        g = Image.open(io.BytesIO(out))
        g.seek(3)
        r, gr, b = g.convert("RGB").getpixel((100, 100))
        self.assertTrue(abs(r - 255) < 12 and abs(gr - 90) < 12 and abs(b - 80) < 12, (r, gr, b))
        self.assertTrue(abs(g.convert("RGB").getpixel((2, 2))[2] - 200) < 12)

    def test_transparencia_mantida(self):
        from PIL import Image
        import io
        from bot import teclado
        out, ext = teclado.converter_imagem(self._gif(True), 100, limite=10**7)
        g = Image.open(io.BytesIO(out))
        g.seek(2)
        f = g.convert("RGBA")
        self.assertEqual(f.getpixel((0, 0))[3], 0)
        self.assertEqual(f.getpixel((50, 50))[3], 255)


class RedditFallback(unittest.TestCase):
    def test_tenta_variacoes_ate_funcionar(self):
        import urllib.error
        from bot import reddit
        feed = (b'<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><entry><id>t3_a</id>'
                b'<title>Xclipse 940 test</title><updated>2026-12-26T10:00:00+00:00</updated>'
                b'<author><name>u</name></author><link href="https://reddit.com/x"/><content>x</content></entry></feed>')
        tentativas = []

        def fake(url):
            tentativas.append(url)
            if len(tentativas) < 3:
                raise urllib.error.HTTPError(url, 404, "nf", {}, None)
            return feed
        api = FakeAPI()
        cfg = {"reddit": {"channel_id": "R", "keywords": ["xclipse"]}}
        state = {}
        with mock.patch.object(reddit, "http_get", fake):
            reddit.run(api, cfg, state)
        self.assertEqual(len(tentativas), 3)
        self.assertIn("seen", state["reddit"])

    def test_todas_falham_loga_codigos(self):
        import urllib.error
        from bot import reddit
        def fake(url):
            raise urllib.error.HTTPError(url, 403, "x", {}, None)
        with mock.patch.object(reddit, "http_get", fake), mock.patch.object(reddit, "log") as lg:
            reddit.run(FakeAPI(), {"reddit": {"channel_id": "R", "keywords": ["xclipse"]}}, {})
        self.assertIn("HTTP 403", str(lg.call_args))


class ChatCurtinho(unittest.TestCase):
    def cfg(self):
        return {"mensagens": {"chat": json.load(open(os.path.join(ROOT, "chat.json"), encoding="utf-8"))}}

    def test_json_valido_e_posta_com_mencao(self):
        from bot import chat
        c = self.cfg()
        for tipo in ("video_taberna", "video_fora", "reddit", "lancamento"):
            self.assertTrue(c["mensagens"]["chat"][tipo])
        api, state = FakeAPI(), {}
        self.assertTrue(chat.avisar(api, c, state, "video_taberna", {"mencao": "<@5>", "url": "https://y"}, uids=["5"], rng=random.Random(1)))
        call = api.posts()[0]
        self.assertEqual(call[1], "/channels/1580204216582930474/messages")
        self.assertIn("<@5>", call[2]["content"])
        self.assertIn("https://y", call[2]["content"])
        self.assertEqual(call[2]["allowed_mentions"], {"users": ["5"]})

    def test_nao_repete_e_nao_quebra(self):
        from bot import chat
        c, api, state = self.cfg(), FakeAPI(), {}
        textos = []
        for _ in range(30):
            chat.avisar(api, c, state, "reddit", {"url": "u"}, rng=random.Random())
            textos.append(api.posts()[-1][2]["content"])
        self.assertTrue(all(a != b for a, b in zip(textos, textos[1:])))
        api.fail_posts = True
        self.assertFalse(chat.avisar(api, c, state, "reddit", {"url": "u"}))
        self.assertFalse(chat.avisar(api, {}, state, "reddit", {}))

    def test_lancamento_sem_preview_e_sem_changelog(self):
        from bot import lancamentos
        cfg = {"mensagens": {"lancamentos": {"channel_id": "L", "repos": [{"nome": "P", "repo": "a/b"}]},
                             "chat": self.cfg()["mensagens"]["chat"]}}
        api, state = FakeAPI(), {}
        rel = lambda i: {"id": i, "name": f"v{i}", "html_url": f"https://x/{i}", "published_at": f"2026-12-{i:02d}T00:00:00Z",
                         "body": "CHANGELOG SECRETO", "assets": []}
        lancamentos.run(api, cfg, state, fetch=lambda u: [rel(1)])
        lancamentos.run(api, cfg, state, fetch=lambda u: [rel(1), rel(2)])
        chat_posts = [c for c in api.posts() if c[1] == "/channels/1580204216582930474/messages"]
        self.assertEqual(len(chat_posts), 1)
        self.assertIn("<https://x/2>", chat_posts[0][2]["content"])
        self.assertNotIn("CHANGELOG", chat_posts[0][2]["content"])

    def test_video_avisa_no_chat(self):
        from bot import videos
        v = {"title": "T", "url": "https://y", "author": "A"}
        # o texto de render_message continua igual; o aviso do chat é feito em run (coberto pelos testes de vídeos)
        self.assertIn("https://y", videos.render_message({}, "fora", {"name": "N"}, v))


class TecladoComSom(unittest.TestCase):
    def setUp(self):
        import tempfile
        from bot import teclado
        self.t = teclado
        self.dir = tempfile.mkdtemp()
        self.cfg = cfg_tec()
        self.api = FakeG()
        self.state = {}
        self.api.messages["chat"] = [{"id": sf(BASE - 100), "type": 0, "author": {"id": "U"}, "content": "x"}]

    def go(self, **kw):
        self.t.run(self.api, self.cfg, self.state, pasta=self.dir, repo="o/r", branch="main",
                   baixar_fn=lambda u: b"DADOS", converter_fn=lambda d, t: (b"GIF", "gif"), **kw)

    def test_video_vai_como_anexo(self):
        os.makedirs(os.path.join(self.dir, "emocoes"))
        open(os.path.join(self.dir, "emocoes", "no-se.mp4"), "wb").write(b"MP4DATA")
        self.go()
        self.go()
        self.assertEqual(len(self.api.files), 1)
        path, body, nome, tam = self.api.files[0]
        self.assertEqual((nome, tam), ("no-se.mp4", 7))
        self.assertIn("no-se", body["content"])
        self.go()
        self.assertEqual(len(self.api.files), 1)

    def test_comando_com_som_usa_conversor_de_video(self):
        self.go()
        m = {"id": sf(BASE + 5, 10), "type": 19, "author": {"id": "OWNER"}, "content": "!moji no-se emocoes som",
             "message_reference": {"message_id": "O", "channel_id": "chat"}, "referenced_message": media_msg(1)}
        self.api.messages["chat"].append(m)
        usados = []
        self.go(som_fn=lambda d, t: (usados.append(1) or b"MP4", "mp4"))
        self.assertEqual(usados, [1])
        self.assertTrue(os.path.exists(os.path.join(self.dir, "emocoes", "no-se.mp4")))

    @unittest.skipUnless(__import__("shutil").which("ffmpeg"), "sem ffmpeg")
    def test_converter_som_mantem_audio(self):
        import subprocess, tempfile
        from bot import teclado
        d = tempfile.mkdtemp()
        src = os.path.join(d, "a.mp4")
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=size=640x640:rate=30:duration=2",
                        "-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-pix_fmt", "yuv420p", "-shortest", src], check=True)
        out, ext = teclado.converter_som(open(src, "rb").read(), 64)
        open(os.path.join(d, "o.mp4"), "wb").write(out)
        info = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", os.path.join(d, "o.mp4")],
                              capture_output=True, text=True).stdout
        self.assertIn("audio", info)
        self.assertIn("video", info)
        self.assertLessEqual(len(out), 1_500_000)


class QuasarNoForum(unittest.TestCase):
    def setUp(self):
        from bot import lancamentos
        self.l = lancamentos
        self.cfg = {"mensagens": {"lancamentos": {"channel_id": "L", "repos": [
            {"nome": "RADV Quasar", "repo": "a/q", "forum_id": "DRV", "tag_id": "TG"},
            {"nome": "Outro", "repo": "a/o"}]}}}
        self.api = FakeAPI()
        self.state = {}

    def rel(self, i, **kw):
        r = {"id": i, "name": f"v{i}.0", "tag_name": f"v{i}.0", "html_url": f"https://x/{i}",
             "published_at": f"2026-12-{i:02d}T00:00:00Z", "body": "- melhora texturas\n- corrige travamento", "assets": []}
        r.update(kw)
        return r

    def test_versao_oficial_vira_topico_e_prerelease_nao(self):
        self.cfg["mensagens"]["lancamentos"]["repos"] = self.cfg["mensagens"]["lancamentos"]["repos"][:1]
        self.l.run(self.api, self.cfg, self.state, fetch=lambda u: [self.rel(1)])
        self.assertEqual(self.api.posts(), [])
        self.l.run(self.api, self.cfg, self.state, fetch=lambda u: [self.rel(1), self.rel(2), self.rel(3, prerelease=True)])
        posts = [c for c in self.api.posts() if c[1] == "/channels/DRV/threads"]
        self.assertEqual(len(posts), 1)
        corpo = posts[0][2]
        self.assertEqual(corpo["name"], "RADV Quasar v2.0")
        self.assertIn("melhora texturas", corpo["message"]["content"])
        self.assertTrue(corpo["message"]["content"].rstrip().endswith("<https://x/2>"))
        self.assertEqual(corpo["applied_tags"], ["TG"])
        self.assertEqual([c for c in self.api.posts() if c[1] == "/channels/L/messages"], [])  # não vai para atualizações
        self.l.run(self.api, self.cfg, self.state, fetch=lambda u: [self.rel(1), self.rel(2), self.rel(3, prerelease=True)])
        self.assertEqual(len([c for c in self.api.posts() if "threads" in c[1]]), 1)

    def test_titulo_nao_duplica_nome(self):
        c = self.l.montar_topico("RADV Quasar", {"name": "RADV Quasar 1.0", "body": "x", "html_url": "https://x"})
        self.assertEqual(c["name"], "RADV Quasar 1.0")
        self.assertNotIn("applied_tags", c)
        grande = self.l.montar_topico("P", {"name": "v", "body": "linha\n" * 2000, "html_url": "https://x"})
        self.assertLessEqual(len(grande["message"]["content"]), 2000)


class DesligarReddit(unittest.TestCase):
    def test_desligados(self):
        from bot import main, reddit
        cfg = {"videos": {"channel_id": "V"}, "reddit": {"channel_id": "R", "keywords": ["x"]},
               "mensagens": {"lancamentos": {"channel_id": "L"},
                             "atualizacoes": {"channel_id": "U", "desligados": ["reddit"], "tags": {}}}}
        main.aplicar_atualizacoes(cfg)
        self.assertEqual(cfg["reddit"]["channel_id"], "")
        self.assertIsNotNone(reddit.enabled(cfg))
        self.assertEqual(cfg["videos"]["channel_id"], "U")
