"""Run the real classic game loop headless as a watcher and as somebody who arrived while a round was running."""

import os
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame

from game import app as app_module
from game import display, fonts, render, settings, sim
from shared import dependencies, multiplayer
from tests.helpers import temp_data_dir


class WatchingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp_data_dir()
        pygame.init()
        fonts.clear()
        display.init(scale=1.0)
        potato = pygame.Surface((78, 116), pygame.SRCALPHA)
        potato.fill((200, 150, 80))
        self.app = mock.MagicMock()
        self.app.clock = mock.Mock()
        self.app.clock.tick.return_value = 16
        self.app.controls.classify.return_value = None
        self.app.name = "tester"
        self.app.sprites = render.SpriteCache(potato)
        self.app.powerup_types = sim.load_powerup_types(dependencies.get_assets_dir())
        self.app.remote_skins.sprites.return_value = render.SpriteCache(potato)
        self.settings = {**settings.load(), "max_fps": 0}

    def client(self, **kw):
        client = multiplayer.GameClient("sid", "tester", **kw)
        client.client_id = "me"
        client.remote_players["o"] = {
            "id": "o", "name": "other", "alive": True, "in_round": True, "score": 3, "ready": False,
            "curr_x": 100.0, "curr_y": 300.0, "curr_rot": 0.0, "curr_dist": 600.0,
            "target_x": 100.0, "target_y": 300.0, "target_rot": 0.0, "target_dist": 600.0}
        client.remote_players["dead"] = {**client.remote_players["o"], "id": "dead", "name": "gone", "alive": False}
        return client

    async def run_loop(self, client, frames, **setup_kw):
        calls = {"n": 0}

        def events():
            calls["n"] += 1
            return [pygame.event.Event(pygame.QUIT)] if calls["n"] > frames else []

        self.app.mp_client = client
        setup = app_module.RunSetup(sim.RunConfig.standard(99), multiplayer=True, **setup_kw)
        with mock.patch.object(app_module.settings, "load", return_value=self.settings), \
                mock.patch.object(display, "events", events):
            return await app_module.App.run_once(self.app, setup)

    async def test_a_watcher_sees_the_round_through_somebody_elses_eyes(self):
        client = self.client(spectator=True)
        with mock.patch.object(client, "send") as send:
            self.assertEqual(await self.run_loop(client, 60, spectate=True), "exit")
        send.assert_not_called()                # a watcher says nothing
        self.app._mp_died.assert_not_called()   # and never "dies"

    async def test_somebody_arriving_mid_round_waits_and_starts_with_the_next_one(self):
        client = self.client()
        self.assertEqual(await self.run_loop(client, 30, spectate=True), "exit")
        client.should_start_game = True         # the next round begins: back to the game with a new setup
        self.assertEqual(await self.run_loop(client, 30, spectate=True), "restart")

    async def test_a_watcher_leaves_with_escape(self):
        client = self.client(spectator=True)
        sent = {"done": False}

        def events():
            if sent["done"]:
                return []
            sent["done"] = True
            return [pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode="")]

        self.app.mp_client = client
        setup = app_module.RunSetup(sim.RunConfig.standard(99), multiplayer=True, spectate=True)
        with mock.patch.object(app_module.settings, "load", return_value=self.settings), \
                mock.patch.object(display, "events", events):
            self.assertEqual(await app_module.App.run_once(self.app, setup), "menu")

    def test_the_setup_for_each_kind_of_arrival(self):
        make = app_module.App._multiplayer_setup

        class Fake:
            _new_seed = staticmethod(lambda: 5)

        def setup_for(client):
            fake = Fake()
            fake.mp_client = client
            return make(fake)

        watcher = self.client(spectator=True)
        watcher.current_seed = 11
        self.assertTrue(setup_for(watcher).spectate)
        late_classic = self.client()
        late_classic.late_join = True
        setup = setup_for(late_classic)
        self.assertTrue(setup.spectate)       # classic: watch until the round ends...
        self.assertFalse(setup_for(late_classic).spectate)   # ...and the next call (the next round) is a normal start
        late_oil = self.client()
        late_oil.mode, late_oil.late_join, late_oil.join_dist = "oil", True, 640.0
        setup = setup_for(late_oil)
        self.assertEqual((setup.oil, setup.spectate, setup.start_height), (True, False, 640.0))
        normal = setup_for(self.client())
        self.assertEqual((normal.spectate, normal.start_height), (False, 0.0))


if __name__ == "__main__":
    unittest.main()
