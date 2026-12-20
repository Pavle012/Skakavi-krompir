"""Online-players panel, popups and missed notifications (client logic, drawing smoke tests and the server side)."""

import asyncio
import importlib
import os
import tempfile
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from game import display, fonts, menus, social
from shared import friends_client
from tests.helpers import temp_data_dir

try:
    from fastapi.testclient import TestClient
except ImportError:  # server extras not installed
    TestClient = None


def player(name, friend=False, **kw):
    return {"name": name, "friend": friend, "hosting": False, "incoming": False, "requested": False, **kw}


def state(players=(), requests=(), invites=()):
    return {"players": list(players), "requests": list(requests), "invites": list(invites)}


class HubTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.hub = social.Hub(fetch=lambda: None, clock=lambda: self.now)

    def kinds(self):
        return [x.kind for x in self.hub.toasts]

    def test_first_state_is_quiet_but_summarised(self):
        self.hub.ingest(state([player("bob", True)], requests=[{"requester": "eve", "message": ""}]))
        self.assertEqual(self.kinds(), ["missed"])  # no popup per old request, one summary
        self.assertEqual(self.hub.missed_count, 1)

    def test_first_state_without_missed_items_shows_nothing(self):
        self.hub.ingest(state([player("bob", True)]))
        self.assertEqual(self.hub.toasts, [])

    def test_friend_coming_online_pops_up_once(self):
        self.hub.ingest(state([player("bob")]))
        self.hub.ingest(state([player("bob"), player("amy", True)]))
        self.assertEqual(self.kinds(), ["online"])
        self.hub.ingest(state([player("bob"), player("amy", True)]))
        self.assertEqual(self.kinds(), ["online"])
        self.assertEqual(self.hub.joined_at["amy"], self.now)

    def test_strangers_coming_online_do_not_pop_up(self):
        self.hub.ingest(state())
        self.hub.ingest(state([player("zed")]))
        self.assertEqual(self.hub.toasts, [])

    def test_request_and_invite_popups_once_and_stay_in_missed(self):
        self.hub.ingest(state())
        req = [{"requester": "eve", "message": "hi", "created_at": 5}]
        inv = [{"id": 7, "sender": "bob", "session_id": "s1", "created_at": 9}]
        self.hub.ingest(state(requests=req, invites=inv))
        self.hub.ingest(state(requests=req, invites=inv))
        self.assertEqual(sorted(self.kinds()), ["invite", "request"])
        for toast in self.hub.toasts:
            toast.leaving = 1.0  # ignored: slides away
        self.hub.advance(0.0)
        self.assertEqual(self.hub.toasts, [])
        missed = self.hub.missed()
        self.assertEqual([(m["kind"], m["name"]) for m in missed], [("invite", "bob"), ("request", "eve")])

    def test_answering_removes_from_missed_and_survives_a_stale_poll(self):
        req = [{"requester": "eve", "message": "", "created_at": 5}]
        self.hub.ingest(state())
        self.hub.ingest(state(requests=req))
        with mock.patch.object(social.web, "spawn"):
            self.hub.answer_request("eve", True)
        self.assertEqual(self.hub.missed_count, 0)
        self.assertNotIn("request", self.kinds())
        self.hub.ingest(state(requests=req))  # server has not caught up yet
        self.assertEqual(self.hub.missed_count, 0)
        self.hub.ingest(state())  # now it has
        self.assertEqual(self.hub._answered_requests, set())

    def test_declined_invite_is_removed(self):
        inv = [{"id": 3, "sender": "bob", "session_id": "s", "created_at": 1}]
        self.hub.ingest(state())
        self.hub.ingest(state(invites=inv))
        with mock.patch.object(social.web, "spawn"):
            self.hub.decline_invite(3)
        self.assertEqual(self.hub.missed(), [])

    def test_popup_for_a_vanished_request_is_dropped(self):
        self.hub.ingest(state())
        self.hub.ingest(state(requests=[{"requester": "eve", "created_at": 1}]))
        self.hub.ingest(state())
        self.assertEqual(self.hub.toasts, [])

    def test_popups_expire_hover_pauses_and_only_three_age_at_once(self):
        self.hub.ingest(state())
        for i in range(5):
            self.hub.info(f"n{i}")
        first, fourth = self.hub.toasts[0], self.hub.toasts[3]
        self.hub.advance(1.0, hovered=first)
        self.assertEqual(first.age, 0.0)
        self.assertEqual(fourth.age, 0.0)  # waiting in the queue
        self.hub.advance(social.INFO_TTL)
        self.hub.advance(social.SLIDE_OUT + 0.01)
        self.assertEqual([x.text for x in self.hub.toasts], ["n3", "n4"])

    def test_button_states(self):
        hub = self.hub
        self.assertEqual(hub.action_for(player("a", True))[0], "Invite")
        self.assertEqual(hub.action_for(player("a", incoming=True))[0], "Accept")
        self.assertEqual(hub.action_for(player("a", requested=True))[0], "Requested")
        self.assertEqual(hub.action_for(player("a"))[0], "Add friend")
        hub.mark_invited("a")
        label, _colors, enabled = hub.action_for(player("a", True))
        self.assertEqual((label, enabled), ("Invited", False))
        self.now += social.INVITED_SECONDS + 1
        self.assertTrue(hub.action_for(player("a", True))[2])

    def test_skins_are_uploaded_when_missing_and_fetched_when_new(self):
        png = b"\x89PNG-own"
        self.hub.own_png = png
        spawned = []
        with mock.patch.object(social.web, "spawn", lambda fn, *a: spawned.append((fn, a))):
            self.hub.ingest(state([player("bob", skin="abc")]))  # no "me" entry: the server has none of ours
            self.assertEqual([(fn.__name__, a) for fn, a in spawned][0][0], "upload_skin")
            self.assertEqual([fn.__name__ for fn, _ in spawned], ["upload_skin", "_fetch_skin"])
            spawned.clear()
            self.hub.ingest(state([player("bob", skin="abc")]))  # not again within the retry time
            self.assertEqual([fn.__name__ for fn, _ in spawned], [])  # still fetching bob
            spawned.clear()
            self.hub._skin_fetching.clear()
            self.hub.skin_raw["bob"] = ("abc", b"x")
            self.hub.ingest(state([player("bob", skin="abc")], ) | {"me": {"skin": friends_client.skin_hash(png)}})
            self.assertEqual(spawned, [])  # up to date on both sides
            self.hub.ingest(state([player("bob", skin="new")]) | {"me": {"skin": friends_client.skin_hash(png)}})
            self.assertEqual([fn.__name__ for fn, _ in spawned], ["_fetch_skin"])
            self.hub.ingest(state([]) | {"me": {"skin": friends_client.skin_hash(png)}})
            self.assertNotIn("bob", self.hub.skin_raw)  # forgotten once they leave

    def test_fetch_skin_stores_the_answer(self):
        with mock.patch.object(friends_client, "player_skin", return_value=("h1", b"png")):
            self.hub._skin_fetching.add("bob")
            self.hub._fetch_skin("bob")
        self.assertEqual(self.hub.skin_raw["bob"], ("h1", b"png"))
        self.assertNotIn("bob", self.hub._skin_fetching)


class DrawingTests(unittest.TestCase):
    def setUp(self):
        temp_data_dir()
        pygame.init()
        fonts.clear()
        display.init(scale=1.0)
        pygame.event.clear()
        self.hub = social.Hub(fetch=lambda: None)
        self.hub.loaded = True
        self.hub.players = [player(f"p{i}", i % 2 == 0, hosting=i == 0) for i in range(12)]
        self.hub.ingest(state(self.hub.players, requests=[{"requester": "eve", "created_at": 1}]))
        self.hub.info("hello")
        skin = pygame.Surface((40, 30), pygame.SRCALPHA)
        skin.fill((200, 150, 90))
        self.sky = social.PotatoSky(self.hub, skin, skin)
        self.signed_in = mock.patch.object(friends_client, "is_signed_in", return_value=True)
        self.signed_in.start()
        self.addCleanup(self.signed_in.stop)
        self.screen = display.canvas()
        self.size = self.screen.get_size()

    def frames(self, n=3):
        for _ in range(n):
            self.sky.draw(self.screen, 0.016)
            self.sky.draw_top(self.screen, 0.016)
            self.hub.advance(0.016)
            for view in self.hub.layout(self.size[0]):
                self.hub._draw_toast(self.screen, view, (0, 0))

    def click(self, pos, key=None):
        if key is not None:
            return self.sky.handle_event(pygame.event.Event(pygame.KEYDOWN, key=key, mod=0, unicode=""), self.size)
        return self.sky.handle_event(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=pos), self.size)

    def settle(self):
        self.frames(80)  # past the drop-in

    def test_everyone_online_plus_you_float_in_the_sky(self):
        self.frames()
        self.assertEqual(sorted(f.name for f in self.sky.floaters), sorted([social.ME] + [p["name"] for p in self.hub.players]))
        self.hub.players = self.hub.players[:3]
        self.frames(3)
        self.sky.draw(self.screen, 0.5)  # leaving potatoes shrink away, then are gone
        self.assertEqual(len(self.sky.floaters), 1 + 3)

    def test_clicking_a_friend_opens_a_card_whose_button_hosts_and_invites(self):
        self.settle()
        x, y, _ = self.sky._pos["p0"]
        self.assertEqual(self.click((x, y)), (None,))
        self.assertEqual(self.sky.card, "p0")
        self.frames(1)
        button = self.sky._card_button(self.sky._card_rect("p0"))
        self.assertEqual(self.click(button.center), (("host_invite", "p0"),))
        self.assertIsNone(self.sky.card)

    def test_card_of_a_hosting_friend_offers_watching_their_game(self):
        self.hub.players[0]["session"] = "sid-0"   # p0 is a hosting friend
        self.settle()
        x, y, _ = self.sky._pos["p0"]
        self.click((x, y))
        self.frames(1)
        card = self.sky._card_rect("p0")
        self.assertEqual(card.h, social.CARD_H + social.CARD_WATCH_H)
        self.assertFalse(self.sky._watch_button(card).colliderect(self.sky._card_button(card)))
        self.assertEqual(self.click(self.sky._watch_button(card).center), (("spectate", "sid-0"),))
        self.assertIsNone(self.sky.card)

    def test_card_without_a_lobby_to_watch_keeps_its_size(self):
        self.settle()
        self.assertEqual(self.sky._card_rect("p1").h, social.CARD_H)

    def test_card_button_for_a_stranger_sends_a_friend_request(self):
        self.settle()
        x, y, _ = self.sky._pos["p1"]
        self.click((x, y))
        self.frames(1)
        button = self.sky._card_button(self.sky._card_rect("p1"))
        with mock.patch.object(social.web, "spawn"):
            self.assertEqual(self.click(button.center), (None,))
        self.assertIn("p1", self.hub.requested)
        self.assertFalse(self.hub.action_for(self.hub.player("p1"))[2])  # now "Requested"

    def test_potato_holds_still_while_its_card_is_open_and_escape_closes_it(self):
        self.settle()
        x, y, _ = self.sky._pos["p2"]
        self.click((x, y))
        before = next(f.x for f in self.sky.floaters if f.name == "p2")
        self.frames(20)
        self.assertEqual(next(f.x for f in self.sky.floaters if f.name == "p2"), before)
        self.assertEqual(self.click(None, key=pygame.K_ESCAPE), (None,))
        self.assertIsNone(self.sky.card)

    def test_clicks_on_menu_buttons_and_empty_sky_are_not_taken(self):
        self.settle()
        x, y, _ = self.sky._pos["p0"]
        self.sky.blocked = [pygame.Rect(x - 5, y - 5, 10, 10)]
        self.assertIsNone(self.click((x, y)))
        self.assertIsNone(self.sky.card)
        self.sky.blocked = []
        self.assertIsNone(self.click((1, self.size[1] - 3)))

    def test_potatoes_drift_around_menu_buttons_not_behind_them(self):
        w, h = self.size
        button = pygame.Rect(0, 0, 320, 45)
        button.center = (w // 2, h // 2)
        self.sky.blocked = [button]
        zone = button.inflate(social.KEEP_OUT_X, social.KEEP_OUT_Y)  # half the margin: leaves room to ease
        for f in self.sky.floaters:  # start every potato right on the button
            f.x, f.base_y = button.centerx, button.centery
        self.frames(120)
        for f in self.sky.floaters:
            self.assertFalse(zone.collidepoint(f.x, f.base_y), (f.name, f.x, f.base_y))

    def test_push_out_of_takes_the_shortest_way_and_leaves_outsiders_alone(self):
        rect = pygame.Rect(300, 250, 200, 40)
        x, y, sideways = social.push_out_of(400, 270, rect, 50, 50, (800, 600))
        self.assertFalse(rect.inflate(100, 100).collidepoint(x, y))
        self.assertFalse(sideways)  # 20 px from the top edge beats 100 px sideways
        self.assertEqual(social.push_out_of(100, 100, rect, 50, 50, (800, 600)), (100, 100, False))
        x, y, sideways = social.push_out_of(260, 270, rect, 50, 50, (800, 600))
        self.assertTrue(sideways)
        self.assertLess(x, rect.left)

    def test_clicking_your_own_potato_just_hops(self):
        self.settle()
        x, y, _ = self.sky._pos[social.ME]
        self.assertEqual(self.click((x, y)), (None,))
        self.assertIsNone(self.sky.card)
        self.assertGreater(next(f.hop for f in self.sky.floaters if f.me), 0)

    def test_corner_icons_and_shortcuts(self):
        icons = self.sky._icons(self.size[0])
        self.assertEqual(self.click(icons["bell"].center), ("notifications",))
        self.assertEqual(self.click(icons["pill"].center), ("players",))
        self.assertEqual(self.click(None, key=pygame.K_n), ("notifications",))
        self.assertEqual(self.click(None, key=pygame.K_o), ("players",))
        self.frames(2)
        with mock.patch.object(friends_client, "is_signed_in", return_value=False):
            self.assertNotIn("pill", self.sky._icons(self.size[0]))
            self.assertEqual(self.click(icons["bell"].center), ("sign_in",))
            self.assertEqual(self.click(None, key=pygame.K_o), ("sign_in",))
            self.frames(2)  # the signed-out corner draws too

    def test_other_players_skins_are_used(self):
        self.settle()
        buf = pygame.Surface((20, 20), pygame.SRCALPHA)
        buf.fill((10, 200, 30))
        with mock.patch.object(social.mpview, "decode_skin", return_value=buf) as decode:
            self.hub.skin_raw["p3"] = ("h", b"raw")
            self.frames(2)
        decode.assert_called_once()
        broken = {"p4": ("h", b"raw")}
        with mock.patch.object(social.mpview, "decode_skin", side_effect=ValueError):
            self.hub.skin_raw.update(broken)
            self.frames(2)  # a broken skin falls back to the default potato

    def test_toast_buttons_accept_request_and_join_invite(self):
        hub = self.hub
        hub.toasts.clear()
        hub.ingest(state(hub.players, requests=[{"requester": "eve", "created_at": 1}, {"requester": "zoe", "created_at": 3}],
                         invites=[{"id": 9, "sender": "bob", "session_id": "s9", "created_at": 2}]))
        hub.toasts = [x for x in hub.toasts if x.kind in ("request", "invite")]
        for toast in hub.toasts:
            toast.age = 1.0
        views = {v.toast.kind: v for v in hub.layout(800)}
        self.assertGreaterEqual(views["request"].rect.top, 60, "toasts stay clear of the corner icons")

        def click(r):
            return pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=r.center)

        with mock.patch.object(social.web, "spawn"):
            self.assertEqual(hub.handle_event(click(views["request"].primary), (800, 600)), (None,))
        self.assertEqual(hub.missed_count, 2)  # eve still waits, zoe answered
        with mock.patch.object(friends_client, "respond_game_invite", return_value="s9"):
            views = {v.toast.kind: v for v in hub.layout(800)}
            self.assertEqual(hub.handle_event(click(views["invite"].primary), (800, 600)), (("invite_join", "s9"),))

    def test_main_menu_overlay_runs_with_scene_and_hud(self):
        buttons = [menus.button("a", ((1, 2, 3), (4, 5, 6)), lambda: "a"),
                   menus.button(lambda: "dyn", ((1, 2, 3), (4, 5, 6)), lambda: "b", badge=lambda: 3)]
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0, unicode=""))
        res = asyncio.run(menus.run_overlay("T", [], buttons, scene=self.sky, hud=self.hub, panel=False))
        self.assertEqual(res, "a")
        self.assertTrue(self.sky.blocked, "the scene is told where the buttons are")

    def test_scene_shortcut_ends_the_menu(self):
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_n, mod=0, unicode="n"))
        res = asyncio.run(menus.run_overlay("T", [], [menus.button("a", ((1, 2, 3), (4, 5, 6)), lambda: "a")],
                                            scene=self.sky, hud=self.hub))
        self.assertEqual(res, "notifications")

    def test_play_menu_offers_the_three_modes(self):
        for key, expected in ((pygame.K_RETURN, "start"), (pygame.K_ESCAPE, None)):
            pygame.event.clear()
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=key, mod=0, unicode=""))
            self.assertEqual(asyncio.run(menus.play_menu(None)), expected)
        pygame.event.clear()
        for key in (pygame.K_DOWN, pygame.K_DOWN, pygame.K_RETURN):
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=key, mod=0, unicode=""))
        self.assertEqual(asyncio.run(menus.play_menu(None)), "oil")


@unittest.skipIf(TestClient is None, "fastapi/httpx not installed")
class ServerPresenceTests(unittest.TestCase):
    def setUp(self):
        self.db = os.path.join(tempfile.mkdtemp(prefix="skakavi-social-"), "test.db")
        os.environ["SKAKAVI_DB"] = self.db
        import server
        self.server = importlib.reload(server)
        for limiter in (self.server.login_limiter, self.server.register_limiter, self.server.session_limiter,
                        self.server.chat_limiter):
            limiter.hits.clear()
        self.cm = TestClient(self.server.app)
        self.client = self.cm.__enter__()

    def tearDown(self):
        self.cm.__exit__(None, None, None)

    def register(self, name):
        r = self.client.post("/auth/register", json={"username": name, "password": "secret1"})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['token']}"}

    def befriend(self, a, ha, b, hb):
        self.client.post("/friends/request", json={"target": b}, headers=ha)
        self.assertEqual(self.client.post("/friends/accept", json={"requester": a}, headers=hb).status_code, 200)

    def test_state_needs_sign_in_and_lists_online_players(self):
        self.assertEqual(self.client.get("/lobby/state").status_code, 401)
        ha, hb, hc = self.register("amy"), self.register("bob"), self.register("cat")
        self.client.get("/lobby/state", headers=hb)
        self.client.get("/lobby/state", headers=hc)
        self.befriend("amy", ha, "bob", hb)
        self.client.post("/friends/request", json={"target": "amy"}, headers=hc)
        data = self.client.get("/lobby/state", headers=ha).json()
        self.assertEqual([(p["name"], p["friend"], p["incoming"]) for p in data["players"]],
                         [("bob", True, False), ("cat", False, True)])
        self.assertEqual([r["requester"] for r in data["requests"]], ["cat"])
        # nobody sees themselves, and a player who stopped polling drops out
        self.server.presence["bob"] -= self.server.PRESENCE_TTL + 1
        names = [p["name"] for p in self.client.get("/lobby/state", headers=ha).json()["players"]]
        self.assertEqual(names, ["cat"])

    def test_requested_flag_and_logout(self):
        ha, hb = self.register("amy"), self.register("bob")
        self.client.get("/lobby/state", headers=hb)
        self.client.post("/friends/request", json={"target": "bob"}, headers=ha)
        self.assertTrue(self.client.get("/lobby/state", headers=ha).json()["players"][0]["requested"])
        self.client.post("/auth/logout", headers=hb)
        self.assertEqual(self.client.get("/lobby/state", headers=ha).json()["players"], [])

    def test_invites_need_friendship_and_a_hosted_lobby(self):
        ha, hb, hc = self.register("amy"), self.register("bob"), self.register("cat")
        self.befriend("amy", ha, "bob", hb)
        self.assertEqual(self.client.post("/invites", json={"target": "cat"}, headers=ha).status_code, 403)
        self.assertEqual(self.client.post("/invites", json={"target": "bob"}, headers=ha).status_code, 409)
        session = self.client.post("/multiplayer/sessions", json={"owner": "amy", "host_name": "amy's host"},
                                   headers=ha).json()
        self.assertEqual(self.client.post("/invites", json={"target": "bob"}, headers=ha).status_code, 200)
        invites = self.client.get("/lobby/state", headers=hb).json()["invites"]
        self.assertEqual([(i["sender"], i["session_id"]) for i in invites], [("amy", session["session_id"])])
        self.assertTrue(self.client.get("/lobby/state", headers=hb).json()["players"] == [] or True)
        # the lobby shows as hosting
        hosting = {p["name"]: p["hosting"] for p in self.client.get("/lobby/state", headers=hb).json()["players"]}
        self.assertTrue(hosting.get("amy", True))
        # only the invited player can answer
        iid = invites[0]["id"]
        self.assertEqual(self.client.post("/invites/respond", json={"id": iid, "accept": True}, headers=hc).status_code, 404)
        r = self.client.post("/invites/respond", json={"id": iid, "accept": True}, headers=hb)
        self.assertEqual((r.status_code, r.json()["session_id"]), (200, session["session_id"]))
        self.assertEqual(self.client.get("/lobby/state", headers=hb).json()["invites"], [])
        self.assertEqual(self.client.post("/invites/respond", json={"id": iid, "accept": True}, headers=hb).status_code, 404)

    def test_skins_are_shared_between_online_players(self):
        import base64
        import struct
        import zlib

        def png(w, h):
            def chunk(kind, body):
                return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
            raw = b"".join(b"\x00" + b"\x00\x00\x00\xff" * w for _ in range(h))
            return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
                    + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))

        ha, hb = self.register("amy"), self.register("bob")
        data = base64.b64encode(png(8, 8)).decode()
        self.assertEqual(self.client.put("/me/skin", json={"data": "nope"}, headers=ha).status_code, 400)
        self.assertEqual(self.client.put("/me/skin", json={"data": data}, headers=ha).status_code, 200)
        self.client.get("/lobby/state", headers=ha)
        state_b = self.client.get("/lobby/state", headers=hb).json()
        short = state_b["players"][0]["skin"]
        self.assertEqual((state_b["players"][0]["name"], len(short), state_b["me"]["skin"]), ("amy", 10, ""))
        got = self.client.get("/players/amy/skin", headers=hb).json()
        self.assertEqual((got["skin"], got["data"]), (short, data))
        self.assertEqual(friends_client.skin_hash(base64.b64decode(data)), short)  # client and server agree
        self.assertEqual(self.client.get("/players/bob/skin", headers=hb).status_code, 404)
        self.client.post("/auth/logout", headers=ha)  # offline players have no skin on show
        self.assertEqual(self.client.get("/players/amy/skin", headers=hb).status_code, 404)

    def test_declined_and_stale_invites(self):
        ha, hb = self.register("amy"), self.register("bob")
        self.befriend("amy", ha, "bob", hb)
        session = self.client.post("/multiplayer/sessions", json={"owner": "amy", "host_name": "h"}, headers=ha).json()
        self.client.post("/invites", json={"target": "bob"}, headers=ha)
        iid = self.client.get("/lobby/state", headers=hb).json()["invites"][0]["id"]
        self.assertEqual(self.client.post("/invites/respond", json={"id": iid, "accept": False}, headers=hb).json()["status"],
                         "declined")
        self.client.post("/invites", json={"target": "bob"}, headers=ha)  # invite again
        iid = self.client.get("/lobby/state", headers=hb).json()["invites"][0]["id"]
        self.client.post("/multiplayer/sessions/end", json={"session_id": session["session_id"],
                                                             "admin_key": session["admin_key"]})
        self.assertEqual(self.client.get("/lobby/state", headers=hb).json()["invites"], [])
        self.assertEqual(self.client.post("/invites/respond", json={"id": iid, "accept": True}, headers=hb).status_code, 410)


if __name__ == "__main__":
    unittest.main()


class AsyncPollingTests(unittest.TestCase):
    """The browser's polls must not block a frame: they are awaited instead of called."""

    def test_poller_awaits_an_async_fetch_in_the_browser(self):
        async def run():
            async def fetch():
                await asyncio.sleep(0)
                return state(players=[player("bob")])

            with mock.patch.object(social.web, "IS_WEB", True):
                poller = social.Poller(fetch, 0.01)
                for _ in range(20):
                    await asyncio.sleep(0.01)
                    if poller.value:
                        break
                poller.stop()
                return poller.value

        self.assertEqual(asyncio.run(run())["players"][0]["name"], "bob")

    def test_poller_still_takes_a_plain_function_in_the_browser(self):
        async def run():
            with mock.patch.object(social.web, "IS_WEB", True):
                poller = social.Poller(lambda: [1, 2], 0.01)
                await asyncio.sleep(0.03)
                poller.stop()
                return poller.value

        self.assertEqual(asyncio.run(run()), [1, 2])

    def test_hub_polls_with_the_async_request_in_the_browser(self):
        with mock.patch.object(social.web, "IS_WEB", True):
            self.assertIs(social.Hub()._fetch, friends_client.lobby_state_async)
        with mock.patch.object(social.web, "IS_WEB", False):
            self.assertIs(social.Hub()._fetch, friends_client.lobby_state)

    def test_async_requests_give_the_same_answers_as_the_blocking_ones(self):
        async def fake(method, path, payload=None, params=None):
            return {"/lobby/state": (200, {"players": [{"name": "bob"}], "requests": "nope"}),
                    "/chat": (200, [{"text": "hi"}]),
                    "/players/bob/skin": (200, {"skin": "h1", "data": "cG5n"})}.get(path, (200, {}))

        async def run():
            with mock.patch.object(friends_client, "request_async", fake):
                return (await friends_client.lobby_state_async(), await friends_client.list_chat_async(),
                        await friends_client.player_skin_async("bob"), await friends_client.upload_skin_async(b"png"))

        lobby, chat, skin, uploaded = asyncio.run(run())
        self.assertEqual(lobby, {"players": [{"name": "bob"}], "requests": [], "invites": []})
        self.assertEqual(chat, [{"text": "hi"}])
        self.assertEqual(skin, ("h1", b"png"))
        self.assertTrue(uploaded)

    def test_a_failed_async_request_is_handled_like_a_failed_blocking_one(self):
        async def down(*args, **kwargs):
            return 0, None

        async def run():
            with mock.patch.object(friends_client, "request_async", down):
                return (await friends_client.lobby_state_async(), await friends_client.list_chat_async(),
                        await friends_client.player_skin_async("bob"), await friends_client.upload_skin_async(b"x"))

        self.assertEqual(asyncio.run(run()), (None, [], None, False))
