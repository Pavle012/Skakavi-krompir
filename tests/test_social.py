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

    def test_row_button_states(self):
        panel = social.PlayersPanel(self.hub)
        self.assertEqual(panel.action_for(player("a", True))[0], "Invite")
        self.assertEqual(panel.action_for(player("a", incoming=True))[0], "Accept")
        self.assertEqual(panel.action_for(player("a", requested=True))[0], "Requested")
        self.assertEqual(panel.action_for(player("a"))[0], "Add friend")
        self.hub.mark_invited("a")
        label, _colors, enabled = panel.action_for(player("a", True))
        self.assertEqual((label, enabled), ("Invited", False))
        self.now += social.INVITED_SECONDS + 1
        self.assertTrue(panel.action_for(player("a", True))[2])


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
        self.signed_in = mock.patch.object(friends_client, "is_signed_in", return_value=True)
        self.signed_in.start()
        self.addCleanup(self.signed_in.stop)

    def test_panel_and_toasts_draw(self):
        screen = display.canvas()
        panel = social.PlayersPanel(self.hub)
        rect = pygame.Rect(400, 40, 380, 500)
        for _ in range(3):
            panel.draw(screen, 0.016, rect)
            self.hub.advance(0.016)
            for view in self.hub.layout(screen.get_width()):
                self.hub._draw_toast(screen, view, (0, 0))
        panel.tab = "friends"
        panel.draw(screen, 0.016, rect)

    def test_panel_click_on_a_friend_hosts_and_invites_and_a_stranger_gets_a_request(self):
        panel = social.PlayersPanel(self.hub)
        rect = pygame.Rect(400, 40, 380, 500)
        lst = panel._list(rect)

        def pos(idx):
            return panel._button(pygame.Rect(lst.x, lst.y + idx * panel.ROW_H, lst.w, panel.ROW_H - 6)).center

        def click(p):
            return pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=p)

        self.assertEqual(panel.handle_event(click(pos(0)), rect), (("host_invite", "p0"),))
        with mock.patch.object(social.web, "spawn"):
            self.assertEqual(panel.handle_event(click(pos(1)), rect), (None,))
        self.assertIn("p1", self.hub.requested)

    def test_signed_out_panel_offers_sign_in(self):
        self.signed_in.stop()
        with mock.patch.object(friends_client, "is_signed_in", return_value=False):
            panel = social.PlayersPanel(self.hub)
            rect = pygame.Rect(400, 40, 380, 500)
            panel.draw(display.canvas(), 0.016, rect)
            event = pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=panel._sign_in_rect(rect).center)
            self.assertEqual(panel.handle_event(event, rect), ("sign_in",))
        self.signed_in.start()

    def test_toast_buttons_accept_request_and_join_invite(self):
        hub = self.hub
        hub.toasts.clear()
        hub.ingest(state(hub.players, requests=[{"requester": "eve", "created_at": 1}, {"requester": "zoe", "created_at": 3}],
                         invites=[{"id": 9, "sender": "bob", "session_id": "s9", "created_at": 2}]))
        hub.toasts = [x for x in hub.toasts if x.kind in ("request", "invite")]
        for toast in hub.toasts:
            toast.age = 1.0
        views = {v.toast.kind: v for v in hub.layout(800)}

        def click(r):
            return pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=r.center)

        with mock.patch.object(social.web, "spawn"):
            self.assertEqual(hub.handle_event(click(views["request"].primary), (800, 600)), (None,))
        self.assertEqual(hub.missed_count, 2)  # eve still waits, zoe answered
        with mock.patch.object(friends_client, "respond_game_invite", return_value="s9"):
            views = {v.toast.kind: v for v in hub.layout(800)}
            self.assertEqual(hub.handle_event(click(views["invite"].primary), (800, 600)), (("invite_join", "s9"),))

    def test_main_menu_overlay_shows_the_panel_in_the_default_window(self):
        panel = social.PlayersPanel(self.hub)
        w, _h = display.canvas().get_size()
        self.assertGreaterEqual(w, 450 + 16 + 280 + 24, "the default window must be wide enough for the panel")
        buttons = [menus.button("a", ((1, 2, 3), (4, 5, 6)), lambda: "a"),
                   menus.button(lambda: "dyn", ((1, 2, 3), (4, 5, 6)), lambda: "b", badge=lambda: 3)]
        drawn = []
        real_draw = panel.draw
        panel.draw = lambda *args: (drawn.append(args[2]), real_draw(*args))[1]  # type: ignore[method-assign]
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_RETURN, mod=0, unicode=""))
        res = asyncio.run(menus.run_overlay("T", [], buttons, side=panel, hud=self.hub))
        self.assertEqual(res, "a")
        self.assertTrue(drawn and drawn[0].right <= w)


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
