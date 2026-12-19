"""Client side of open lobbies, invite links, spectating and joining a round that is already running."""

import os
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame

from game import mpview, oil
from shared import friends_client, multiplayer

SID = "0b9c1f3e-1111-4222-8333-444455556666"


class InviteLinkTests(unittest.TestCase):
    def setUp(self):
        friends_client._web_url = None
        self.addCleanup(setattr, friends_client, "_web_url", None)

    def test_parse_join_code_takes_plain_codes_and_links(self):
        self.assertEqual(friends_client.parse_join_code(f"  {SID} "), SID)
        self.assertEqual(friends_client.parse_join_code(f"https://play.example.com/#join={SID}"), SID)
        self.assertEqual(friends_client.parse_join_code(f"join={SID}&x=1"), SID)
        self.assertEqual(friends_client.parse_join_code(""), "")

    def test_invite_link_points_at_the_web_version_the_server_reports(self):
        with mock.patch.object(friends_client, "_request", return_value=(200, {"web_url": "https://play.example.com"})):
            self.assertEqual(friends_client.invite_link(SID), f"https://play.example.com/#join={SID}")
        self.assertEqual(friends_client.parse_join_code(friends_client.invite_link(SID)), SID)

    def test_no_web_version_means_no_link_and_an_unreachable_server_is_asked_again(self):
        with mock.patch.object(friends_client, "_request", return_value=(200, {"web_url": ""})):
            self.assertEqual(friends_client.invite_link(SID), "")
        friends_client._web_url = None
        with mock.patch.object(friends_client, "_request", return_value=(0, None)):
            self.assertEqual(friends_client.invite_link(SID), "")
        self.assertIsNone(friends_client._web_url)  # not cached: the next try may succeed

    def test_spectator_socket_url(self):
        self.assertTrue(friends_client.multiplayer_websocket_url(SID, spectate=True).endswith(f"/{SID}?spectate=1"))
        self.assertTrue(friends_client.multiplayer_websocket_url(SID).endswith(f"/{SID}"))


class ClientTests(unittest.TestCase):
    @staticmethod
    def welcome(**extra):
        return {"type": "welcome", "id": "me", "seed": 7, "round": 2, "protocol": 4, "mode": "classic", **extra}

    def test_arriving_during_a_round_starts_the_game_straight_away_once(self):
        client = multiplayer.GameClient(SID, "late")
        client.process_packet(self.welcome(in_progress=True, join_dist=None))
        self.assertTrue(client.should_start_game)
        self.assertEqual(client.take_late_join(), (True, None))
        self.assertEqual(client.take_late_join(), (False, None))  # reported once

    def test_rising_oil_latecomer_gets_the_height_to_start_at(self):
        client = multiplayer.GameClient(SID, "late")
        client.process_packet(self.welcome(mode="oil", in_progress=True, join_dist=85.0))
        self.assertEqual(client.take_late_join(), (True, 85.0))

    def test_a_quiet_lobby_is_not_a_late_join(self):
        client = multiplayer.GameClient(SID, "early")
        client.process_packet(self.welcome(in_progress=False))
        self.assertFalse(client.should_start_game)
        self.assertEqual(client.take_late_join(), (False, None))

    def test_spectator_is_not_in_the_roster_and_sends_nothing(self):
        client = multiplayer.GameClient(SID, "watcher", spectator=True)
        client.running, client.socket = True, mock.Mock()
        client.process_packet(self.welcome(spectator=True))
        client.send_update(1, 2, 3, True, 0, dist=5, force=True)
        client.send_ready(True)
        client.send_skin()
        client.socket.send.assert_not_called()
        self.assertEqual(client.roster(), [])
        self.assertFalse(client.is_admin)

    def test_a_server_that_does_not_know_spectators_is_left_at_once(self):
        client = multiplayer.GameClient(SID, "watcher", spectator=True)
        client.running, client.socket = True, mock.Mock()
        client.process_packet(self.welcome())  # an old server: no "spectator": true, we would have become a player
        self.assertTrue(client.connection_error)
        self.assertFalse(client.running)

    def test_the_host_sees_and_changes_whether_the_lobby_is_open(self):
        client = multiplayer.GameClient(SID, "host", admin_key="k")
        client.running, client.socket = True, mock.Mock()
        self.assertTrue(client.public)
        client.process_packet({"type": "state_update", "mode": "classic", "public": False, "players": []})
        self.assertFalse(client.public)
        client.admin_public(True)
        self.assertEqual(client.socket.send.call_args[0][0], '{"type": "admin_public", "public": true}')

    def test_lobbies_are_created_open_unless_told_otherwise(self):
        with mock.patch.object(friends_client, "create_multiplayer_session",
                               return_value={"session_id": SID, "admin_key": "k"}) as create:
            multiplayer.SessionHost("me").start()
            multiplayer.SessionHost("me").start(public=False)
        self.assertEqual([c.kwargs["public"] for c in create.call_args_list], [True, False])


class ArrivingMidRoundTests(unittest.TestCase):
    def test_climb_starts_on_the_platform_at_or_below_the_height(self):
        climb = oil.Climb(123, start_y=850.0)
        self.assertLessEqual(climb.y, 850.0)
        self.assertGreater(climb.y, 850.0 - oil.ROW_MAX)
        self.assertIs(climb.ground, next(p for p in climb.level.platforms if p.y == climb.y))
        self.assertEqual(climb.oil, climb.y + oil.OIL_START)
        self.assertFalse(climb.dead)
        start_y, start_oil = climb.y, climb.oil
        for _ in range(30):  # it stands still on its platform and the oil is already rising
            climb.step()
        self.assertEqual(climb.y, start_y)
        self.assertGreater(climb.oil, start_oil)

    def test_a_normal_start_is_unchanged(self):
        a, b = oil.Climb(5), oil.Climb(5, 0.0)
        self.assertEqual((a.x, a.y, a.oil, a.steps), (b.x, b.y, b.oil, b.steps))
        self.assertEqual((a.y, a.oil), (0.0, oil.OIL_START))

    def test_server_start_score_is_never_above_what_the_climb_reports(self):
        for seed in range(20):
            climb = oil.Climb(seed, start_y=1234.0)
            server_score = max(0, int(1234.0 // oil.PX_PER_METRE) - 3)
            self.assertLessEqual(server_score, climb.score)  # or its first update would be rejected


class WatcherPanelTests(unittest.TestCase):
    def test_a_watcher_only_gets_a_leave_button(self):
        pygame.init()
        screen = pygame.Surface((800, 600))
        hits = mpview.draw_spectator_panel(screen, 0, status=[], my_ready=False, is_host=False, watcher=True)
        self.assertEqual(list(hits.buttons), ["leave"])
        hits = mpview.draw_spectator_panel(screen, 0, status=[], my_ready=False, is_host=False)
        self.assertEqual(list(hits.buttons), ["ready", "leave"])


if __name__ == "__main__":
    unittest.main()
