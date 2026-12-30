import copy
import datetime
import json
import os
import random
import tempfile
import unittest

from bot import engajamento, levels, lancamentos, main, permissoes, quadro, rank
from bot.history import History
from tests.test_bot import BASE, FakeAPI, NoRandom, msg, sf
from tests.test_novos import FakeG, cfg_tec, media_msg

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENG = json.load(open(os.path.join(ROOT, "engajamento.json"), encoding="utf-8"))
BRT = datetime.timezone(datetime.timedelta(hours=-3))


def t(dia, h=0, m=0):
    """Horário de Brasília em dezembro de 2026 (25 = sexta, 26 = sábado, 27 = domingo, 28 = segunda)."""
    return datetime.datetime(2026, 12, dia, h, m, tzinfo=BRT).timestamp()


def cfg_eng(**mudancas):
    e = copy.deepcopy(ENG)
    e.update(mudancas)
    return {"guild_id": "G", "mensagens": {"engajamento": e}, "levels": {
        "xp_channel_ids": ["chat"], "xp_per_message": [50, 50], "cooldown_seconds": 60,
        "thresholds": [0, 100, 300], "names": ["Viajante", "Freguês", "Hóspede"],
        "role_ids": ["r1", "r2", "r3"]}}


class Tempo(unittest.TestCase):
    def setUp(self):
        self.cfg = cfg_eng()

    def test_xp_dobrado_so_sexta_e_sabado(self):
        m = lambda ts: engajamento.multiplicador(self.cfg, ts)
        self.assertEqual(m(t(24, 23, 59)), 1)   # quinta
        self.assertEqual(m(t(25, 0, 0)), 2)     # sexta 00:00
        self.assertEqual(m(t(26, 23, 59)), 2)   # sábado 23:59
        self.assertEqual(m(t(27, 0, 0)), 1)     # domingo 00:00 já é normal
        self.assertEqual(m(t(28, 12)), 1)

    def test_xp_dobrado_desligado(self):
        self.cfg["mensagens"]["engajamento"]["xp_dobrado"]["ativo"] = False
        self.assertEqual(engajamento.multiplicador(self.cfg, t(25, 12)), 1)

    def test_semana_comeca_no_domingo(self):
        sid = lambda ts: engajamento.semana_id(self.cfg, ts)
        self.assertEqual(sid(t(26, 23, 59)), "2026-12-20")
        self.assertEqual(sid(t(27, 0, 0)), "2026-12-27")
        self.assertEqual(sid(t(28, 12)), "2026-12-27")
        self.assertEqual(sid(t(20, 0, 1)), "2026-12-20")

    def test_registrar_fecha_a_semana_na_virada(self):
        st = {}
        engajamento.registrar(self.cfg, st, "A", 10, t(26, 23, 59))
        engajamento.registrar(self.cfg, st, "A", 20, t(27, 0, 1))
        s = st["semana"]
        self.assertEqual((s["id"], s["xp"]), ("2026-12-27", {"A": 20}))
        self.assertEqual(s["fechadas"], [{"id": "2026-12-20", "xp": {"A": 10}, "anunciada": False}])


class XpNosNiveis(unittest.TestCase):
    def test_sexta_vale_dobro_e_conta_na_semana(self):
        cfg = cfg_eng()
        api, state, hist = FakeAPI(), {}, History({})
        api.messages["chat"] = [msg("A", t(24, 12))]
        levels.run(api, cfg, state, hist, rng=NoRandom())  # semeia
        api.members = {"A": {"roles": []}, "B": {"roles": []}}
        api.messages["chat"] += [msg("A", t(24, 13), 1),   # quinta: 50
                                 msg("B", t(25, 13), 2)]   # sexta: 100
        levels.run(api, cfg, state, hist, rng=NoRandom())
        us = state["levels"]["users"]
        self.assertEqual((us["A"]["xp"], us["B"]["xp"]), (50, 100))
        self.assertEqual(state["semana"]["xp"], {"A": 50, "B": 100})

    def test_sem_engajamento_nada_muda(self):
        cfg = cfg_eng()
        cfg["mensagens"] = {}
        api, state = FakeAPI(), {}
        api.messages["chat"] = [msg("A", t(25, 10))]
        levels.run(api, cfg, state, History({}), rng=NoRandom())
        api.members = {"A": {"roles": []}}
        api.messages["chat"].append(msg("A", t(25, 11), 1))
        levels.run(api, cfg, state, History({}), rng=NoRandom())
        self.assertEqual(state["levels"]["users"]["A"]["xp"], 50)
        self.assertNotIn("semana", state)


class AvisoXpDobrado(unittest.TestCase):
    def test_avisa_inicio_e_fim_uma_vez_cada(self):
        cfg, api, state = cfg_eng(), FakeAPI(), {}
        rng = random.Random(0)
        run = lambda ts: engajamento.run(api, cfg, state, now=ts, rng=rng)
        run(t(24, 12))
        self.assertEqual(api.posts(), [])
        run(t(25, 0, 5))
        self.assertEqual(len(api.posts()), 1)
        corpo = api.posts()[0][2]["content"]
        self.assertTrue(corpo.startswith("🍻 **XP EM DOBRO**"))
        self.assertIn("domingo 00h", corpo + "domingo 00h")
        self.assertEqual(api.posts()[0][1], "/channels/1580204216582930474/messages")
        run(t(25, 18))
        run(t(26, 12))
        self.assertEqual(len(api.posts()), 1)
        run(t(27, 0, 5))
        self.assertEqual(len(api.posts()), 2)
        run(t(27, 10))
        run(t(28, 10))
        self.assertEqual(len(api.posts()), 2)

    def test_falha_ao_postar_tenta_de_novo(self):
        cfg, api, state = cfg_eng(), FakeAPI(), {}
        api.fail_posts = True
        engajamento.run(api, cfg, state, now=t(25, 1), rng=random.Random(0))
        self.assertFalse(state["engajamento"].get("xp2_aberto"))
        api.fail_posts = False
        engajamento.run(api, cfg, state, now=t(25, 1, 6), rng=random.Random(0))
        self.assertEqual(len(api.posts()), 1)


class DestaqueSemanal(unittest.TestCase):
    def setUp(self):
        self.cfg = cfg_eng()
        self.cfg["mensagens"]["engajamento"]["xp_dobrado"]["ativo"] = False  # isola o teste da semana
        self.api = FakeAPI()
        self.state = {"semana": {"id": "2026-12-27", "xp": {}, "fechadas": [
            {"id": "2026-12-20", "xp": {"A": 500, "B": 300, "C": 100, "D": 50}, "anunciada": False}]}}
        self.rng = random.Random(1)

    def run_(self, ts, shared=None):
        engajamento.run(self.api, self.cfg, self.state, shared=shared, now=ts, rng=self.rng)

    def test_so_anuncia_na_segunda_ao_meio_dia(self):
        self.run_(t(27, 12))
        self.assertEqual(self.api.posts(), [])
        self.run_(t(28, 11, 59))
        self.assertEqual(self.api.posts(), [])
        self.run_(t(28, 12, 1))
        self.assertEqual(len(self.api.posts()), 1)
        corpo = self.api.posts()[0][2]
        self.assertIn("<@A> — 500 XP", corpo["content"])
        self.assertIn("🥉 <@C> — 100 XP", corpo["content"])
        self.assertNotIn("<@D>", corpo["content"])
        self.assertEqual(corpo["allowed_mentions"], {"users": ["A", "B", "C"]})
        self.assertTrue(corpo["content"].startswith("🏆 **DESTAQUES DA SEMANA**"))
        self.run_(t(28, 12, 10))
        self.assertEqual(len(self.api.posts()), 1)

    def test_quem_saiu_do_servidor_nao_aparece(self):
        self.run_(t(28, 13), shared={"member_ids": {"B", "C", "D"}})
        self.assertIn("<@B> — 300 XP", self.api.posts()[0][2]["content"])
        self.assertNotIn("<@A>", self.api.posts()[0][2]["content"])

    def test_semana_antiga_demais_nao_e_anunciada(self):
        self.run_(t(28, 12) + 5 * 86400)
        self.assertEqual(self.api.posts(), [])
        self.assertTrue(self.state["semana"]["fechadas"][0]["anunciada"])

    def test_cargo_de_destaque_troca_de_dono(self):
        self.cfg["mensagens"]["engajamento"]["semana"]["cargo_destaque_id"] = "RD"
        self.state["semana"]["destaque"] = ["VELHO"]
        self.api.members = {"A": {"roles": []}, "VELHO": {"roles": ["RD"]}}
        self.run_(t(28, 13))
        self.assertEqual(self.api.members["A"]["roles"], ["RD"])
        self.assertEqual(self.api.members["VELHO"]["roles"], [])
        self.assertEqual(self.state["semana"]["destaque"], ["A"])


class Rank(unittest.TestCase):
    def setUp(self):
        self.cfg = cfg_eng()
        self.cfg["mensagens"]["engajamento"]["rank"]["canais"] = ["chat"]
        self.api = FakeAPI()
        self.state = {"levels": {"users": {"A": {"xp": 150}, "B": {"xp": 400}, "C": {"xp": 20}}}}
        self.api.messages["chat"] = [msg("B", BASE - 500, 0)]
        self.shared = {"member_names": {"A": "Ana", "B": "Beto", "C": "Cris"}}

    def go(self, now):
        rank.run(self.api, self.cfg, self.state, self.shared, now=now)

    def pedir(self, uid, seq, texto="!rank", ts=None):
        m = msg(uid, ts or BASE + seq, seq)
        m["content"] = texto
        self.api.messages["chat"].append(m)
        return m

    def test_primeira_execucao_nao_responde_comandos_antigos(self):
        self.pedir("A", 1)
        self.state.pop("rank", None)
        self.api.messages["chat"].insert(0, self.api.messages["chat"].pop())  # o comando já estava lá
        self.go(BASE + 10)
        self.assertEqual(self.api.posts(), [])

    def test_responde_marcando_quem_pediu_e_apaga_depois(self):
        self.go(BASE)  # semeia
        pedido = self.pedir("A", 1)
        self.go(BASE + 60)
        self.assertEqual(len(self.api.posts()), 1)
        corpo = self.api.posts()[0][2]
        self.assertTrue(corpo["content"].startswith("<@A> "))
        self.assertIn("Beto", corpo["content"])
        self.assertIn("**Você:** #2 · Freguês · 150 XP — faltam **150 XP** para **Hóspede**", corpo["content"])
        self.assertEqual(corpo["allowed_mentions"], {"users": ["A"]})
        self.assertEqual(corpo["message_reference"]["message_id"], pedido["id"])
        self.go(BASE + 3000)
        self.assertEqual([c for c in self.api.calls if c[0] == "DELETE"], [])
        self.go(BASE + 60 + 3601)
        apagou = [c for c in self.api.calls if c[0] == "DELETE"]
        self.assertEqual(len(apagou), 1)
        self.assertTrue(apagou[0][1].startswith("/channels/chat/messages/m"))
        self.assertEqual(self.state["rank"]["apagar"], [])

    def test_espera_entre_pedidos_bots_e_outros_textos(self):
        self.go(BASE)
        self.pedir("A", 1)
        self.pedir("A", 2)                       # repetido logo em seguida
        m = self.pedir("Z", 3, "!rank")
        m["author"]["bot"] = True                # bot não conta
        self.pedir("C", 4, "oi pessoal")
        self.pedir("C", 5, "!ranking")           # outro comando
        self.go(BASE + 60)
        self.assertEqual(len(self.api.posts()), 1)
        self.pedir("A", 6, ts=BASE + 700)
        self.go(BASE + 700)                      # passou o tempo de espera
        self.assertEqual(len(self.api.posts()), 2)

    def test_quem_nao_tem_xp(self):
        self.go(BASE)
        self.pedir("Z", 1)
        self.go(BASE + 60)
        self.assertIn("ainda não tem XP", self.api.posts()[0][2]["content"])

    def test_nivel_maximo(self):
        self.state["levels"]["users"]["B"]["xp"] = 9999
        self.go(BASE)
        self.pedir("B", 1)
        self.go(BASE + 60)
        self.assertIn("nível máximo", self.api.posts()[0][2]["content"])

    def test_desligado(self):
        self.assertIsNone(rank.enabled(self.cfg))
        self.cfg["mensagens"]["engajamento"]["rank"]["ativo"] = False
        self.assertIsNotNone(rank.enabled(self.cfg))


class Permissoes(unittest.TestCase):
    def setUp(self):
        self.api = FakeG()
        self.api.members = {"D": {"roles": ["RD"]}, "R": {"roles": ["RR"]}, "N": {"roles": []}}
        self.cfg = {"guild_id": "G", "mensagens": {"engajamento": {"permissoes": {
            "usuarios": ["ADM"], "cargos": {"DTB": "RD", "GER": "", "REC": "RR"},
            "comandos": {"moji": ["DTB", "GER"], "vote": ["DTB", "GER", "REC"]}}}}}

    def pode(self, uid, cmd, **kw):
        return permissoes.pode(self.api, self.cfg, uid, cmd, {}, **kw)

    def test_dono_e_usuarios_sempre(self):
        self.assertTrue(self.pode("OWNER", "moji"))
        self.assertTrue(self.pode("ADM", "vote"))
        self.assertTrue(self.pode("X", "moji", extras=["X"]))

    def test_por_cargo_e_por_comando(self):
        self.assertTrue(self.pode("D", "moji"))
        self.assertFalse(self.pode("R", "moji"))
        self.assertTrue(self.pode("R", "vote"))
        self.assertFalse(self.pode("N", "vote"))
        self.assertFalse(self.pode("SUMIU", "vote"))  # não está no servidor

    def test_cargo_sem_id_nao_libera_ninguem(self):
        self.cfg["mensagens"]["engajamento"]["permissoes"]["cargos"]["DTB"] = ""
        self.assertFalse(self.pode("D", "moji"))

    def test_comando_desconhecido(self):
        self.assertFalse(self.pode("D", "outro"))


class TecladoPorCargo(unittest.TestCase):
    def setUp(self):
        from bot import teclado
        self.t = teclado
        self.dir = tempfile.mkdtemp()
        self.cfg = cfg_tec()
        self.cfg["mensagens"]["engajamento"] = {"permissoes": {
            "cargos": {"DTB": "RD"}, "comandos": {"moji": ["DTB"]}}}
        self.api = FakeG()
        self.api.members = {"U": {"roles": ["RD"]}, "V": {"roles": []}}
        self.state = {}
        self.api.messages["chat"] = [{"id": sf(BASE - 100), "type": 0, "author": {"id": "U"}, "content": "x"}]

    def go(self):
        self.t.run(self.api, self.cfg, self.state, pasta=self.dir, repo="o/r", branch="main",
                   baixar_fn=lambda u: b"D", converter_fn=lambda d, tam: (b"GIF89a-ok", "gif"))

    def comando(self, autor, seq):
        self.api.messages["chat"].append({
            "id": sf(BASE + 5, seq), "type": 19, "author": {"id": autor}, "content": "!moji oi geral",
            "message_reference": {"message_id": "O", "channel_id": "chat"}, "referenced_message": media_msg(1)})

    def test_cargo_libera_e_sem_cargo_nao(self):
        self.go()
        self.comando("V", 10)
        self.go()
        self.assertFalse(os.path.exists(os.path.join(self.dir, "geral", "oi.gif")))
        self.comando("U", 11)
        self.go()
        self.assertTrue(os.path.exists(os.path.join(self.dir, "geral", "oi.gif")))


class EmbedDeLancamento(unittest.TestCase):
    def test_nome_nao_repete(self):
        rel = {"id": 1, "name": "Peanuts Native 0.2.3", "html_url": "https://x", "body": "ok"}
        b = lancamentos.montar("Peanuts Native", rel, "🚀 **LANÇAMENTO**")
        self.assertEqual(b["embeds"][0]["title"], "🚀 Peanuts Native 0.2.3")
        self.assertEqual(b["content"], "🚀 **LANÇAMENTO** · Peanuts Native 0.2.3")

    def test_nome_entra_quando_a_versao_nao_traz(self):
        b = lancamentos.montar("GameNative", {"id": 1, "tag_name": "v1.2", "html_url": "https://x"})
        self.assertEqual(b["embeds"][0]["title"], "🚀 GameNative v1.2")

    def test_changelog_curto(self):
        texto = "Primeiro parágrafo.\n\n" + ("palavra " * 400)
        b = lancamentos.montar("P", {"id": 1, "name": "v1", "html_url": "https://x", "body": texto})
        d = b["embeds"][0]["description"]
        self.assertLessEqual(len(d), lancamentos.DESC_EMBED + 3)
        self.assertTrue(d.startswith("Primeiro parágrafo."))
        self.assertTrue(d.endswith("…"))


class ConfigEnviada(unittest.TestCase):
    def test_limiares_do_arquivo_batem_com_os_nomes(self):
        conf = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
        cfg = {"levels": copy.deepcopy(conf["levels"]), "mensagens": {"engajamento": ENG}}
        main.aplicar_engajamento(cfg)
        th = cfg["levels"]["thresholds"]
        self.assertEqual(th, [0, 350, 800, 1770, 2905, 3680, 4485, 5600, 6680, 8300])
        self.assertEqual(len(th), len(cfg["levels"]["names"]))
        self.assertEqual(th, sorted(th))
        self.assertIsNone(levels.enabled({"guild_id": "G", "levels": cfg["levels"]}))

    def test_tamanho_diferente_e_ignorado(self):
        cfg = {"levels": {"thresholds": [0, 10], "names": ["a", "b"]},
               "mensagens": {"engajamento": {"niveis_thresholds": [0, 1, 2]}}}
        main.aplicar_engajamento(cfg)
        self.assertEqual(cfg["levels"]["thresholds"], [0, 10])

    def test_quadro_desligado_pelo_arquivo(self):
        at = json.load(open(os.path.join(ROOT, "atualizacoes.json"), encoding="utf-8"))
        mens = json.load(open(os.path.join(ROOT, "mensagens.json"), encoding="utf-8"))
        cfg = {"mensagens": {"atualizacoes": at, "quadro": mens["quadro"], "lancamentos": {},
                             "levelup": {}}}
        main.aplicar_atualizacoes(cfg)
        self.assertIsNotNone(quadro.enabled(cfg))

    def test_modulos_ligados(self):
        cfg = {"guild_id": "G", "mensagens": {"engajamento": ENG},
               "levels": {"thresholds": [0, 1]}}
        self.assertIsNone(engajamento.enabled(cfg))
        self.assertIsNone(rank.enabled(cfg))
        self.assertIsNotNone(engajamento.enabled({"mensagens": {}}))


if __name__ == "__main__":
    unittest.main()
