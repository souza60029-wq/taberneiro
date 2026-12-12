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
from tests.test_bot import BASE, FakeAPI, NoRandom, msg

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
        self.assertIn("P: v3", body["embeds"][0]["title"])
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


class Teclado(unittest.TestCase):
    def setUp(self):
        import tempfile
        from bot import teclado
        self.t = teclado
        self.dir = tempfile.mkdtemp()
        for n in ("a.gif", "b.png", "ruim nome.gif", "x.txt"):
            open(os.path.join(self.dir, n), "wb").write(b"x")
        self.cfg = {"mensagens": {"teclado": {"channel_id": "T"}}}
        self.api = FakeAPI()
        self.state = {}
        self.api.delete = lambda path, reason=None: self.api.calls.append(("DELETE", path, None))

    def go(self):
        self.t.run(self.api, self.cfg, self.state, pasta=self.dir, repo="o/r", branch="main")

    def test_posta_link_so_das_imagens_validas(self):
        self.go()
        textos = [c[2]["content"] for c in self.api.posts()]
        self.assertEqual(textos, ["https://raw.githubusercontent.com/o/r/main/emojis/a.gif",
                                  "https://raw.githubusercontent.com/o/r/main/emojis/b.png"])

    def test_nao_repete_e_apaga_removido(self):
        self.go()
        self.go()
        self.assertEqual(len(self.api.posts()), 2)
        os.remove(os.path.join(self.dir, "a.gif"))
        self.go()
        self.assertTrue(any(c[0] == "DELETE" for c in self.api.calls))
        self.assertNotIn("a.gif", self.state["teclado"])

    def test_desligado_sem_canal(self):
        self.assertIsNotNone(self.t.enabled({"mensagens": {"teclado": {}}}))
