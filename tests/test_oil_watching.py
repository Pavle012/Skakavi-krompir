"""Watching a Rising Oil round: the watched potato's oil has to reach the watcher and be drawn."""

import os
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame

from game import display, fonts, oil, oilfx, oilmode, render, settings
from shared import multiplayer
from tests.helpers import temp_data_dir


def state(**kw):
    player = {"id": "o", "name": "other", "x": 300.0, "y": 0.0, "rot": 0.0, "dist": 900.0, "alive": True,
              "ready": False, "score": 18, "in_round": True, "oil": 700.0, **kw}
    return {"type": "state_update", "mode": "oil", "players": [player]}


class OilRelayTests(unittest.TestCase):
    def test_the_oil_height_is_followed_and_snaps_on_a_new_round(self):
        client = multiplayer.GameClient("sid", "w", spectator=True)
        client.process_packet(state())
        other = client.remote_players["o"]
        self.assertEqual(other["curr_oil"], 700.0)
        client.process_packet(state(oil=750.0))
        client.update_interpolation(0.5)
        self.assertEqual(other["curr_oil"], 725.0)
        client.process_packet(state(oil=oil.OIL_START, dist=0.0))
        self.assertEqual(other["curr_oil"], oil.OIL_START)

    def test_a_server_without_oil_heights_is_tolerated(self):
        client = multiplayer.GameClient("sid", "w", spectator=True)
        packet = state()
        del packet["players"][0]["oil"]
        client.process_packet(packet)
        client.process_packet(packet)
        client.update_interpolation(0.5)
        self.assertIsNone(client.remote_players["o"]["curr_oil"])


class OilWatchingTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_watcher_of_a_one_player_lobby_sees_that_players_oil(self):
        temp_data_dir()
        pygame.init()
        fonts.clear()
        display.init(scale=1.0)
        potato = pygame.Surface((78, 116), pygame.SRCALPHA)
        app = mock.MagicMock()
        app.clock.tick.return_value = 16
        app.controls.classify.return_value = None
        app.controls.joysticks = {}
        app.sprites = render.SpriteCache(potato)
        app.remote_skins.sprites.return_value = render.SpriteCache(potato)
        client = multiplayer.GameClient("sid", "w", spectator=True)
        client.client_id, client.mode = "me", "oil"
        client.process_packet(state())
        app.mp_client = client
        frames = iter([[]] * 5 + [[pygame.event.Event(pygame.QUIT)]])
        saved = {**settings.load(), "max_fps": 0}
        with mock.patch.object(oilmode.settings, "load", return_value=saved), \
                mock.patch.object(display, "events", lambda: next(frames)), \
                mock.patch.object(oilfx.OilFX, "draw_oil") as draw_oil:
            self.assertEqual(await oilmode.play(app, 5, multiplayer=True, spectate=True), "exit")
        self.assertEqual(draw_oil.call_count, 5)
        # the camera is on the watched potato (900), so its oil (700) is 200 px below its feet
        surface_y = draw_oil.call_args.args[1]
        self.assertEqual(surface_y, int(display.canvas().get_height() * 0.62 + 200))


if __name__ == "__main__":
    unittest.main()
