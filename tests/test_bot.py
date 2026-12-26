import copy
import datetime
import unittest
from unittest import mock

from bot import levels, modlog, videos
from bot.discord_api import DiscordError
from bot.history import History
from bot.util import DISCORD_EPOCH_MS, scrub

BASE = 1_800_000_000  # um instante qualquer (segundos)


def sf(ts, seq=0):
    """ID do Discord (snowflake) para um horário."""
    return str(((int(ts * 1000) - DISCORD_EPOCH_MS) << 22) | seq)


class FakeAPI:
    def __init__(self):
        self.messages = {}   # canal -> lista de mensagens
        self.members = {}    # id -> {"roles": [...], "nick": ...}
        self.channels = {}   # id -> {"type": n}
        self.audit = {"audit_log_entries": [], "users": []}
        self.calls = []      # escritas: (metodo, caminho, corpo)
        self.fail_posts = False
        self.fail_files = False
        self.list_forbidden = False
        self.sent = {}       # id -> mensagem postada pelo bot
        self.files = []      # (caminho, corpo, nome do arquivo, tamanho)
        self._seq = 0

    def get(self, path, params=None):
        params = params or {}
        parts = path.strip("/").split("/")
        if parts[0] == "guilds" and len(parts) == 3 and parts[2] == "members":
            if self.list_forbidden:
                raise DiscordError(403, None, "GET", path)
            rows = [{"user": {"id": uid, "bot": m.get("bot", False)}, "roles": list(m["roles"])}
                    for uid, m in sorted(self.members.items(), key=lambda kv: int(kv[0]))
                    if int(uid) > int(params.get("after", 0))]
            return rows[:params.get("limit", 1000)]
        if parts[0] == "channels" and len(parts) == 3 and parts[2] == "messages":
            msgs = sorted(self.messages.get(parts[1], []), key=lambda m: int(m["id"]), reverse=True)
            if "after" in params:
                msgs = [m for m in msgs if int(m["id"]) > int(params["after"])]
                msgs = msgs[-params["limit"]:]  # as mais antigas depois do cursor
            else:
                msgs = msgs[:params["limit"]]
            return copy.deepcopy(msgs)
        if parts[0] == "channels" and len(parts) == 4 and parts[2] == "messages":
            if parts[3] not in self.sent:
                raise DiscordError(404, None, "GET", path)
            return copy.deepcopy(self.sent[parts[3]])
        if parts[0] == "channels" and len(parts) == 2:
            return self.channels.get(parts[1], {"type": 0})
        if parts[0] == "guilds" and parts[2] == "members":
            if parts[3] not in self.members:
                raise DiscordError(404, None, "GET", path)
            return copy.deepcopy(self.members[parts[3]])
        if parts[0] == "guilds" and parts[2] == "audit-logs":
            return copy.deepcopy(self.audit)
        raise AssertionError(f"GET inesperado: {path}")

    def _write(self, method, path, body):
        if self.fail_posts and method == "POST":
            raise DiscordError(403, None, method, path)
        self.calls.append((method, path, body))
        parts = path.strip("/").split("/")
        if parts[0] == "guilds" and len(parts) == 6 and parts[2] == "members" and parts[4] == "roles":
            roles = self.members[parts[3]]["roles"]
            if method == "PUT" and parts[5] not in roles:
                roles.append(parts[5])
            if method == "DELETE" and parts[5] in roles:
                roles.remove(parts[5])

    def _store(self, path, body):
        self._seq += 1
        mid = f"m{self._seq}"
        self.sent[mid] = {"id": mid, "content": (body or {}).get("content")}
        return {"id": mid}

    def post(self, path, body=None, reason=None):
        self._write("POST", path, body)
        return self._store(path, body)

    def post_file(self, path, body, filename, content, content_type="image/gif"):
        if self.fail_files:
            raise DiscordError(403, None, "POST", path)
        self._write("POST", path, body)
        self.files.append((path, body, filename, len(content)))
        return self._store(path, body)

    def patch(self, path, body=None, reason=None):
        mid = path.strip("/").split("/")[-1]
        if mid not in self.sent:
            raise DiscordError(404, None, "PATCH", path)
        self.calls.append(("PATCH", path, body))
        self.sent[mid]["content"] = body.get("content")
        return {"id": mid}

    def put(self, path, body=None, reason=None):
        self._write("PUT", path, body)

    def delete(self, path, reason=None):
        self._write("DELETE", path, None)

    def posts(self):
        return [c for c in self.calls if c[0] == "POST"]


def msg(uid, ts, seq=0, bot=False, mtype=0, username="u"):
    return {"id": sf(ts, seq), "type": mtype,
            "author": {"id": uid, "username": username, "global_name": username.upper(), "bot": bot}}


class NoRandom:
    def randint(self, a, b):
        return a


class LevelsTest(unittest.TestCase):
    def setUp(self):
        self.cfg = {"guild_id": "G", "levels": {
            "xp_channel_ids": ["chat"], "xp_per_message": [50, 50], "cooldown_seconds": 60,
            "thresholds": [0, 100, 300], "names": ["Viajante", "Freguês", "Hóspede"],
            "role_ids": ["r1", "r2", "r3"]}}
        self.api = FakeAPI()
        self.state = {}
        self.hist = History({})

    def run_levels(self):
        levels.run(self.api, self.cfg, self.state, self.hist, rng=NoRandom())

    def test_enabled_checks(self):
        self.assertIsNone(levels.enabled(self.cfg))
        bad = copy.deepcopy(self.cfg)
        bad["levels"]["role_ids"] = ["", "", ""]
        self.assertIsNotNone(levels.enabled(bad))
        bad = copy.deepcopy(self.cfg)
        bad["levels"]["names"] = ["só um"]
        self.assertIsNotNone(levels.enabled(bad))

    def test_seed_ignores_old_messages(self):
        self.api.messages["chat"] = [msg("A", BASE)]
        self.run_levels()
        self.assertEqual(self.state["levels"]["users"], {})
        self.assertEqual(self.state["levels"]["cursors"]["chat"], sf(BASE))

    def test_xp_cooldown_roles_and_announcement(self):
        self.api.messages["chat"] = [msg("A", BASE - 1000)]
        self.run_levels()  # semeia
        self.api.members = {"A": {"roles": ["staff"]}, "B": {"roles": []}}
        self.api.messages["chat"] += [
            msg("A", BASE, 1), msg("A", BASE + 30, 2),   # 2ª cai no intervalo de espera
            msg("B", BASE + 5, 3),
            msg("A", BASE + 70, 4),                      # soma 50 -> 100 XP -> nível 2
            msg("X", BASE + 80, 5, bot=True),            # bot não conta
            msg("A", BASE + 90, 6, mtype=7),             # mensagem de sistema não conta
        ]
        self.run_levels()
        users = self.state["levels"]["users"]
        self.assertEqual(users["A"]["xp"], 100)
        self.assertEqual(users["B"]["xp"], 50)
        self.assertNotIn("X", users)
        self.assertEqual(users["A"]["role_level"], 2)
        self.assertEqual(users["B"]["role_level"], 1)
        self.assertEqual(sorted(self.api.members["A"]["roles"]), ["r2", "staff"])  # troca r1->r2, mantém staff
        self.assertEqual(self.api.members["B"]["roles"], ["r1"])
        texts = [c[2]["content"] for c in self.api.posts()]
        self.assertEqual(len(texts), 1)  # só A subiu (B está no nível 1 pela 1ª vez: sem aviso)
        self.assertIn("<@A>", texts[0])
        self.assertIn("Freguês", texts[0])
        self.assertEqual(self.api.posts()[0][2]["allowed_mentions"], {"parse": []})

    def test_no_double_count_between_runs(self):
        self.run_levels()
        self.api.members = {"A": {"roles": []}}
        self.api.messages["chat"] = [msg("A", BASE, 1)]
        self.run_levels()
        self.run_levels()
        self.assertEqual(self.state["levels"]["users"]["A"]["xp"], 50)

    def test_member_left_does_not_crash_and_retries(self):
        self.run_levels()
        self.api.messages["chat"] = [msg("A", BASE, 1)]
        self.run_levels()  # A não está em members -> 404
        self.assertEqual(self.state["levels"]["users"]["A"]["role_level"], 0)
        self.api.members["A"] = {"roles": []}
        self.api.messages["chat"].append(msg("A", BASE + 100, 2))
        self.run_levels()
        self.assertEqual(self.state["levels"]["users"]["A"]["role_level"], 2)
        self.assertEqual(self.api.members["A"]["roles"], ["r2"])

    def test_names_updated_only_for_known_history_ids(self):
        self.hist.add_names("A", "velho", "Velho", None)
        self.run_levels()
        self.api.members = {"A": {"roles": []}, "B": {"roles": []}}
        self.api.messages["chat"] = [msg("A", BASE, 1, username="novo"), msg("B", BASE, 2, username="b")]
        self.run_levels()
        self.assertIn("novo", self.hist.aliases("A"))
        self.assertFalse(self.hist.has("B"))

    def test_level_for_xp(self):
        t = [0, 100, 300]
        self.assertEqual([levels.level_for_xp(x, t) for x in (0, 99, 100, 299, 300, 9999)], [1, 1, 2, 2, 3, 3])


def feed(entries):
    items = ""
    for vid, title, pub, href in entries:
        items += f"""<entry><yt:videoId>{vid}</yt:videoId><title>{title}</title>
        <link rel="alternate" href="{href}"/><author><name>Canal</name></author>
        <published>{pub}</published></entry>"""
    return ("""<?xml version="1.0"?><feed xmlns:yt="http://www.youtube.com/xml/schemas/2015"
    xmlns="http://www.w3.org/2005/Atom">""" + items + "</feed>").encode()


CID = "UC" + "a" * 22
NOW = datetime.datetime(2026, 12, 10, 12, 0, tzinfo=datetime.timezone.utc)


class VideosTest(unittest.TestCase):
    def setUp(self):
        self.cfg = {"guild_id": "G", "videos": {
            "channel_id": "V", "max_age_hours": 72, "ignore_shorts": True,
            "inside_role_id": "IN", "outside_role_id": "OUT", "default_kind": "fora",
            "messages": {"taberna": "menestrel {mencao} {url}", "fora": "bardo {mencao} {url}"},
            "forum_tags": {"taberna": "tagT", "fora": "tagF"},
            "creators": [{"channel": CID, "discord_id": "111"}]}}
        self.api = FakeAPI()
        self.api.members["111"] = {"roles": ["IN"]}
        self.state = {}
        self.xml = feed([("v1", "Antigo", "2026-12-01T10:00:00+00:00", "https://www.youtube.com/watch?v=v1")])

    def run_videos(self):
        with mock.patch.object(videos, "http_get", lambda url: self.xml):
            videos.run(self.api, self.cfg, self.state, now=NOW)

    def test_seed_then_new_video(self):
        self.run_videos()
        self.assertEqual(self.api.posts(), [])  # primeira vez: só registra
        self.xml = feed([
            ("v1", "Antigo", "2026-12-01T10:00:00+00:00", "https://www.youtube.com/watch?v=v1"),
            ("v2", "Novo vídeo", "2026-12-10T09:00:00+00:00", "https://www.youtube.com/watch?v=v2"),
            ("v3", "Um short", "2026-12-10T10:00:00+00:00", "https://www.youtube.com/shorts/v3"),
        ])
        self.run_videos()
        posts = self.api.posts()
        self.assertEqual(len(posts), 1)
        self.assertEqual(posts[0][1], "/channels/V/messages")
        self.assertIn("watch?v=v2", posts[0][2]["content"])
        self.assertIn("menestrel <@111>", posts[0][2]["content"])
        self.run_videos()
        self.assertEqual(len(self.api.posts()), 1)  # não repete

    def test_novo_video_tambem_avisa_no_chat(self):
        import json as _j
        self.cfg["mensagens"] = {"chat": {"channel_id": "CH", "video_taberna": [{"texto": "viram? {mencao} {url}"}]}}
        self.run_videos()
        self.xml = feed([
            ("v1", "Antigo", "2026-12-01T10:00:00+00:00", "https://www.youtube.com/watch?v=v1"),
            ("v2", "Novo vídeo", "2026-12-10T09:00:00+00:00", "https://www.youtube.com/watch?v=v2")])
        self.run_videos()
        chat_posts = [c for c in self.api.posts() if c[1] == "/channels/CH/messages"]
        self.assertEqual(len(chat_posts), 1)
        self.assertEqual(chat_posts[0][2]["content"], "viram? <@111> https://www.youtube.com/watch?v=v2")
        self.assertEqual(chat_posts[0][2]["allowed_mentions"], {"users": ["111"]})
        self.run_videos()
        self.assertEqual(len([c for c in self.api.posts() if c[1] == "/channels/CH/messages"]), 1)

    def test_old_unseen_video_is_skipped(self):
        self.run_videos()
        self.xml = feed([("v9", "Velhíssimo", "2026-11-01T10:00:00+00:00", "https://www.youtube.com/watch?v=v9")])
        self.run_videos()
        self.assertEqual(self.api.posts(), [])
        self.run_videos()
        self.assertEqual(self.api.posts(), [])

    def test_forum_creates_thread_with_tag(self):
        self.api.channels["V"] = {"type": 15}
        self.api.members["111"]["roles"] = ["OUT"]
        self.run_videos()
        self.xml = feed([("v2", "Novo", "2026-12-10T09:00:00+00:00", "https://www.youtube.com/watch?v=v2")])
        self.run_videos()
        method, path, body = self.api.posts()[0]
        self.assertEqual(path, "/channels/V/threads")
        self.assertEqual(body["applied_tags"], ["tagF"])
        self.assertEqual(body["name"], "Novo")

    def test_failed_post_is_retried_next_run(self):
        self.run_videos()
        self.xml = feed([("v2", "Novo", "2026-12-10T09:00:00+00:00", "https://www.youtube.com/watch?v=v2")])
        self.api.fail_posts = True
        self.run_videos()
        self.api.fail_posts = False
        self.run_videos()
        self.assertEqual(len(self.api.posts()), 1)

    def test_broken_channel_does_not_stop_others(self):
        self.cfg["videos"]["creators"].insert(0, {"name": "Quebrado", "channel": "UC" + "b" * 22})
        calls = []

        def fake_get(url):
            calls.append(url)
            if "b" * 22 in url:
                raise OSError("fora do ar")
            return self.xml
        with mock.patch.object(videos, "http_get", fake_get):
            videos.run(self.api, self.cfg, self.state, now=NOW)
        self.assertIn(CID, self.state["videos"]["seen"])

    def _kind_of(self, roles, present=True):
        if present:
            self.api.members["111"]["roles"] = roles
        else:
            del self.api.members["111"]
        self.run_videos()
        self.xml = feed([("vN", "Novo", "2026-12-10T09:00:00+00:00", "https://www.youtube.com/watch?v=vN")])
        self.run_videos()
        return self.api.posts()[-1][2]["content"]

    def test_kind_is_decided_by_member_role(self):
        self.assertIn("menestrel", self._kind_of(["IN"]))

    def test_outside_role_gives_other_message(self):
        self.assertIn("bardo", self._kind_of(["OUT"]))

    def test_no_role_or_left_server_uses_default(self):
        self.assertIn("bardo", self._kind_of([]))

    def test_member_left_server_uses_default(self):
        self.assertIn("bardo", self._kind_of([], present=False))

    def test_bad_template_falls_back(self):
        self.cfg["videos"]["messages"]["taberna"] = "oi {nao_existe}"
        self.assertIn("🎻", self._kind_of(["IN"]))

    def test_url_always_present_in_message(self):
        self.cfg["videos"]["messages"]["taberna"] = "sem link aqui"
        self.assertIn("watch?v=vN", self._kind_of(["IN"]))

    def test_resolve_channel_id_forms(self):
        st = {}
        self.assertEqual(videos.resolve_channel_id(CID, st), CID)
        self.assertEqual(videos.resolve_channel_id(f"https://www.youtube.com/channel/{CID}", st), CID)
        html = f'<link rel="alternate" type="application/rss+xml" href="https://www.youtube.com/feeds/videos.xml?channel_id={CID}">'
        with mock.patch.object(videos, "http_get", lambda url: html.encode()):
            self.assertEqual(videos.resolve_channel_id("https://www.youtube.com/@fulano", st), CID)
        with mock.patch.object(videos, "http_get", lambda url: b"<html></html>"):
            with self.assertRaises(ValueError):
                videos.resolve_channel_id("https://www.youtube.com/@outro", {})


def audit_entry(seq_ts, action, target, mod="M", reason=None, changes=None):
    return {"id": sf(seq_ts), "action_type": action, "target_id": target, "user_id": mod,
            "reason": reason, "changes": changes or []}


class ModlogTest(unittest.TestCase):
    def setUp(self):
        self.cfg = {"guild_id": "G", "modlog": {"channel_id": "LOG", "backfill_on_first_run": True}}
        self.api = FakeAPI()
        self.state = {}
        self.hist = History({})
        self.api.audit["users"] = [
            {"id": "M", "username": "mod", "global_name": "Moderador"},
            {"id": "T", "username": "troll", "global_name": "Troll"}]

    def run_mod(self):
        modlog.run(self.api, self.cfg, self.state, self.hist)

    def test_ban_timeout_unban_recorded_and_posted(self):
        self.api.members["T"] = {"roles": [], "nick": "apelido"}
        self.api.audit["audit_log_entries"] = [
            audit_entry(BASE + 300, 23, "T"),
            audit_entry(BASE + 200, 24, "T", reason="spam", changes=[
                {"key": "communication_disabled_until", "new_value": "2026-12-11T00:00:00+00:00"}]),
            audit_entry(BASE + 100, 22, "T", reason="flood"),
            audit_entry(BASE + 150, 24, "T", changes=[{"key": "nick", "new_value": "x"}]),  # ignorada
            audit_entry(BASE + 160, 25, "T"),                                               # ignorada
        ]
        self.run_mod()
        self.assertEqual([e["type"] for e in self.hist.data["T"]["events"]], ["ban", "timeout", "unban"])
        posts = self.api.posts()
        self.assertEqual(len(posts), 3)
        self.assertEqual(posts[0][2]["embeds"][0]["title"], "🔨 Banimento")
        self.assertEqual(self.state["audit_cursor"], sf(BASE + 300))
        self.run_mod()
        self.assertEqual(len(self.api.posts()), 3)  # sem repetir

    def test_same_id_with_other_name_is_flagged(self):
        self.api.audit["audit_log_entries"] = [audit_entry(BASE, 22, "T", reason="a")]
        self.run_mod()
        self.api.audit["users"][1] = {"id": "T", "username": "troll_novo", "global_name": "Outro Nome"}
        self.api.audit["audit_log_entries"].append(audit_entry(BASE + 50, 22, "T", reason="b"))
        self.run_mod()
        last = self.api.posts()[-1][2]["embeds"][0]
        flagged = [f for f in last["fields"] if "Nomes já vistos" in f["name"]]
        self.assertEqual(len(flagged), 1)
        self.assertIn("troll", flagged[0]["value"])
        self.assertIn("Outro Nome", flagged[0]["value"])

    def test_failed_post_retried_without_duplicate_event(self):
        self.api.audit["audit_log_entries"] = [audit_entry(BASE, 22, "T")]
        self.api.fail_posts = True
        self.run_mod()
        self.assertEqual(len(self.hist.data["T"]["events"]), 1)
        self.assertFalse(self.hist.data["T"]["events"][0]["posted"])
        self.api.fail_posts = False
        self.run_mod()
        self.assertEqual(len(self.hist.data["T"]["events"]), 1)
        self.assertEqual(len(self.api.posts()), 1)

    def test_no_backfill_option(self):
        self.cfg["modlog"]["backfill_on_first_run"] = False
        self.api.audit["audit_log_entries"] = [audit_entry(BASE, 22, "T")]
        self.run_mod()
        self.assertEqual(self.api.posts(), [])
        self.assertEqual(self.state["audit_cursor"], sf(BASE))
        self.api.audit["audit_log_entries"].append(audit_entry(BASE + 10, 22, "T"))
        self.run_mod()
        self.assertEqual(len(self.api.posts()), 1)

    def test_empty_audit_log(self):
        self.run_mod()
        self.assertEqual(self.state["audit_cursor"], "0")



class MembersTest(unittest.TestCase):
    def setUp(self):
        self.cfg = {"guild_id": "G", "members": {"member_role_id": "MMB", "give_first_level_role": True},
                    "levels": {"role_ids": ["L1", "L2", "L3"]}}
        self.api = FakeAPI()
        self.api.members = {
            "1": {"roles": []},                 # recém-chegado: MMB + L1
            "2": {"roles": ["MMB", "L2"]},      # já completo
            "3": {"roles": [], "bot": True},    # bot: ignorado
            "4": {"roles": ["MMB"]},            # só falta nível
            "5": {"roles": ["L2"]},             # só falta MMB
        }
        self.state = {}

    def test_enabled(self):
        from bot import members
        self.assertIsNone(members.enabled(self.cfg))
        self.assertIsNotNone(members.enabled({"guild_id": "G", "members": {}}))

    def test_grants_missing_roles_only(self):
        from bot import members
        members.run(self.api, self.cfg, self.state)
        roles = {k: sorted(v["roles"]) for k, v in self.api.members.items()}
        self.assertEqual(roles["1"], ["L1", "MMB"])
        self.assertEqual(roles["2"], ["L2", "MMB"])
        self.assertEqual(roles["3"], [])
        self.assertEqual(roles["4"], ["L1", "MMB"])
        self.assertEqual(roles["5"], ["L2", "MMB"])
        n = len(self.api.calls)
        members.run(self.api, self.cfg, self.state)
        self.assertEqual(len(self.api.calls), n)  # segunda rodada não faz nada

    def test_member_with_xp_gets_the_level_they_earned(self):
        from bot import members
        self.state = {"levels": {"users": {"4": {"role_level": 3}}}}
        members.run(self.api, self.cfg, self.state)
        self.assertIn("L3", self.api.members["4"]["roles"])
        self.assertNotIn("L1", self.api.members["4"]["roles"])

    def test_missing_intent_is_reported(self):
        from bot import members
        self.api.list_forbidden = True
        with self.assertRaises(RuntimeError) as cm:
            members.run(self.api, self.cfg, self.state)
        self.assertIn("Server Members Intent", str(cm.exception))


def reddit_feed(entries):
    items = ""
    for pid, title, updated, body in entries:
        items += (f"<entry><id>{pid}</id><title>{title}</title><link href=\"https://reddit.com/{pid}\"/>"
                  f"<updated>{updated}</updated><author><name>/u/fulano</name></author>"
                  f"<content type=\"html\">{body}</content></entry>")
    return ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">' + items + "</feed>").encode()


class RedditTest(unittest.TestCase):
    def setUp(self):
        self.cfg = {"reddit": {"channel_id": "R", "subreddit": "EmulationOnAndroid",
                               "keywords": ["xclipse"], "max_age_hours": 48}}
        self.api = FakeAPI()
        self.state = {}
        self.xml = reddit_feed([("t3_old", "Post antigo", "2026-12-10T08:00:00+00:00", "nada")])

    def run_reddit(self, now=NOW):
        from bot import reddit
        with mock.patch.object(reddit, "http_get", lambda url: self.xml):
            reddit.run(self.api, self.cfg, self.state, now=now)

    def test_seed_then_matching_post(self):
        self.run_reddit()
        self.assertEqual(self.api.posts(), [])
        self.xml = reddit_feed([
            ("t3_old", "Post antigo", "2026-12-10T08:00:00+00:00", "nada"),
            ("t3_a", "Xclipse 940 no Winlator", "2026-12-10T10:00:00+00:00", "teste"),
            ("t3_b", "Dúvida sobre Adreno", "2026-12-10T10:05:00+00:00", "nada a ver"),
            ("t3_c", "Meu emulador", "2026-12-10T10:10:00+00:00", "rodando no &lt;b&gt;Xclipse&lt;/b&gt; 940"),
        ])
        self.run_reddit()
        texts = [c[2]["content"] for c in self.api.posts()]
        self.assertEqual(len(texts), 2)  # t3_a (título) e t3_c (texto do post); t3_b não cita
        self.assertIn("reddit.com/t3_a", texts[0])
        self.assertIn("EmulationOnAndroid", texts[0])
        self.run_reddit()
        self.assertEqual(len(self.api.posts()), 2)  # sem repetir

    def test_old_matching_post_is_ignored(self):
        self.run_reddit()
        self.xml = reddit_feed([("t3_x", "Xclipse", "2026-12-01T10:00:00+00:00", "velho")])
        self.run_reddit()
        self.assertEqual(self.api.posts(), [])

    def test_blocked_by_reddit_does_not_crash(self):
        import urllib.error
        from bot import reddit

        def boom(url):
            raise urllib.error.HTTPError(url, 403, "Forbidden", {}, None)
        with mock.patch.object(reddit, "http_get", boom):
            reddit.run(self.api, self.cfg, self.state, now=NOW)
        self.assertEqual(self.state, {})
        self.assertEqual(self.api.posts(), [])

    def test_enabled(self):
        from bot import reddit
        self.assertIsNone(reddit.enabled(self.cfg))
        self.cfg["reddit"]["channel_id"] = ""
        self.assertIsNotNone(reddit.enabled(self.cfg))


class ScrubTest(unittest.TestCase):
    def test_ids_are_hidden_in_logs(self):
        out = scrub("GET /guilds/123456789012345678/members/987654321098765432 -> HTTP 403")
        self.assertNotRegex(out, r"\d{15}")
        self.assertIn("HTTP 403", out)


if __name__ == "__main__":
    unittest.main()
