"""Rising Oil's looks: they must stay bounded, cheap in the low setting, harmless to draw anywhere, and visual only."""

import inspect
import os
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame

from game import display, fonts, fx, oil, oilfx
from tests.helpers import temp_data_dir


class OilFxTests(unittest.TestCase):
    def setUp(self):
        temp_data_dir()
        pygame.init()
        fonts.clear()
        display.init(scale=1.0)
        self.canvas = display.canvas()
        self.w, self.h = self.canvas.get_size()
        self.left, self.right = (self.w - 600) / 2, (self.w + 600) / 2

    def run_frames(self, effects, n, **kw):
        kw.setdefault("surface_y", self.h * 0.9)
        for _ in range(n):
            effects.update(1 / 60, left=self.left, right=self.right, h=self.h, **kw)

    def draw_all(self, effects, surface_y):
        effects.draw_walls(self.canvas, self.left, 600, 1000.0, self.h)
        effects.draw_oil(self.canvas, surface_y, self.left, self.right)
        effects.draw_particles(self.canvas, surface_y)
        effects.draw_glow(self.canvas, surface_y, self.left, self.right)

    def test_the_oil_comes_alive_by_itself_and_stays_within_the_cap(self):
        effects = oilfx.OilFX(1)
        self.run_frames(effects, 600)
        self.assertGreater(len(effects.parts), 5)
        self.assertLessEqual(len(effects.parts), oilfx.MAX_PARTICLES)
        self.assertIn("bubble", {p.kind for p in effects.parts})

    def test_bursts_never_push_past_the_cap(self):
        effects = oilfx.OilFX(2)
        for _ in range(60):
            effects.death(300, 500)
            effects.pickup(300, 300, "rocket")
            effects.splash(300, 500, 2.0)
        self.assertLessEqual(len(effects.parts), oilfx.MAX_PARTICLES)

    def test_low_effects_use_fewer_particles_and_no_steam(self):
        with mock.patch.object(fx, "lite", return_value=True):
            effects = oilfx.OilFX(3)
            for _ in range(40):
                effects.death(300, 500)
            self.assertLessEqual(len(effects.parts), oilfx.MAX_PARTICLES_LITE)
            effects.parts.clear()
            self.run_frames(effects, 300)
            self.assertNotIn("steam", {p.kind for p in effects.parts})
            self.assertNotIn("ember", {p.kind for p in effects.parts})
            self.draw_all(effects, self.h * 0.7)  # the cheap look draws too

    def test_every_burst_spawns_something_and_it_all_fades_away(self):
        for name, args in (("jump", (300, 400)), ("land", (300, 400, 12)), ("pickup", (300, 300, "shield")),
                           ("sabotage_sent", (300, 300)), ("attacked", ("grease", 300, 400, 600)),
                           ("shield_saved", (300, 600)), ("death", (300, 600)), ("splash", (300, 600))):
            effects = oilfx.OilFX(4)
            getattr(effects, name)(*args)
            self.assertTrue(effects.parts, name)
            self.run_frames(effects, 400, surface_y=None)  # no oil on screen, so no new bubbles either
            self.assertEqual(effects.parts, [], name)

    def test_a_surge_makes_waves_and_a_flash_that_settle(self):
        effects = oilfx.OilFX(5)
        effects.attacked("surge", 300, 400, 600)
        self.assertEqual(effects.ripple, 1.0)
        self.assertGreater(effects.flash, 0)
        self.run_frames(effects, 200)
        self.assertEqual((effects.ripple, effects.flash), (0.0, 0.0))

    def test_danger_grows_as_the_oil_closes_in_and_goes_away_when_dead_or_watching(self):
        def danger_at(gap, **kw):
            effects = oilfx.OilFX(6)
            self.run_frames(effects, 120, surface_y=500.0, player=(300.0, 500.0 - gap), **kw)
            return effects.danger

        self.assertLess(danger_at(400), 0.01)
        self.assertLess(danger_at(250), danger_at(120))
        self.assertGreater(danger_at(60), 0.9)
        effects = oilfx.OilFX(6)
        self.run_frames(effects, 120, surface_y=500.0, player=(300.0, 480.0))
        self.run_frames(effects, 200, surface_y=None, player=None)
        self.assertLess(effects.danger, 0.01)

    def test_a_rocket_leaves_a_flame_trail(self):
        effects = oilfx.OilFX(7)
        self.run_frames(effects, 30, surface_y=None, player=(300.0, 400.0), rocketing=True)
        self.assertTrue(any(p.kind == "spark" for p in effects.parts))

    def test_drawing_works_wherever_the_surface_is(self):
        effects = oilfx.OilFX(8)
        effects.death(300, 500)
        effects.pickup(300, 300, "rocket")
        for surface_y in (-500, 0, self.h * 0.3, self.h - 1, self.h + 400):
            self.run_frames(effects, 20, surface_y=surface_y, player=(300.0, 300.0))
            self.draw_all(effects, surface_y)
        effects.draw_particles(self.canvas, None)  # watching somebody else: no oil, so no anchored bits
        effects.draw_glow(self.canvas, None, self.left, self.right)

    def test_oil_is_drawn_in_the_oil_colours_and_the_glow_tints_the_scene(self):
        effects = oilfx.OilFX(9)
        self.canvas.fill((0, 0, 0))
        y = int(self.h * 0.5)
        effects.draw_oil(self.canvas, y, self.left, self.right)
        r, g, b = self.canvas.get_at((int(self.w / 2), y + 60))[:3]
        self.assertTrue(r > 150 and r > g > b, (r, g, b))  # orange-ish, never blue
        before = self.canvas.get_at((int(self.w / 2), y - 30))[:3]
        effects.danger = 1.0
        effects.draw_glow(self.canvas, y, self.left, self.right)
        self.assertNotEqual(before, self.canvas.get_at((int(self.w / 2), y - 30))[:3])

    def test_same_seed_same_sparkle_and_it_never_touches_the_global_random(self):
        a, b = oilfx.OilFX(11), oilfx.OilFX(11)
        state = __import__("random").getstate()
        for effects in (a, b):
            self.run_frames(effects, 200)
            effects.death(300, 500)
        self.assertEqual(__import__("random").getstate(), state)
        self.assertEqual([(p.kind, round(p.x, 3), round(p.y, 3)) for p in a.parts],
                         [(p.kind, round(p.x, 3), round(p.y, 3)) for p in b.parts])

    def test_effects_and_simulation_do_not_know_each_other(self):
        self.assertNotIn("Climb", inspect.getsource(oilfx))
        self.assertNotIn("import oil", inspect.getsource(oilfx).replace("import oilfx", ""))
        self.assertNotIn("oilfx", inspect.getsource(oil))


class PlayLoopSmokeTests(unittest.IsolatedAsyncioTestCase):
    """Run the real Rising Oil loop headless for a while: solo until it fries, and as a watcher / latecomer."""

    def setUp(self):
        temp_data_dir()
        pygame.init()
        fonts.clear()
        display.init(scale=1.0)
        from game import settings

        self.settings = {**settings.load(), "max_fps": 0}
        self.app = mock.MagicMock()
        self.app.clock = mock.Mock()
        self.app.clock.tick.return_value = 16   # every frame is 16 ms of game time, whatever the real speed
        self.app.controls.classify.return_value = None
        self.app.controls.joysticks = {}
        self.app.name = "tester"
        self.app.sprites.get.return_value = pygame.Surface((48, 60), pygame.SRCALPHA)
        self.app.remote_skins.sprites.return_value.get.return_value = pygame.Surface((48, 60), pygame.SRCALPHA)

    def events_for(self, frames):
        calls = {"n": 0}

        def events():
            calls["n"] += 1
            return [pygame.event.Event(pygame.QUIT)] if calls["n"] > frames else []

        return events

    async def play(self, frames, **kw):
        from game import oilmode

        with mock.patch.object(oilmode.settings, "load", return_value=self.settings), \
                mock.patch.object(display, "events", self.events_for(frames)):
            return await oilmode.play(self.app, 1234, **kw)

    async def test_solo_run_splashes_then_shows_the_fried_screen(self):
        from game import oilmode

        async def fake_overlay(title, *args, **kwargs):
            self.assertEqual(title, oilmode.t("oil.fried"))
            return "menu"

        with mock.patch.object(oilmode.menus, "run_overlay", side_effect=fake_overlay) as overlay:
            self.assertEqual(await self.play(2000), "menu")
        overlay.assert_called_once()

    async def test_watching_a_round_and_arriving_in_the_middle_of_one_both_run(self):
        from shared import multiplayer

        client = multiplayer.GameClient("sid", "tester", spectator=True)
        client.client_id = "me"
        other = {"id": "o", "name": "other", "alive": True, "in_round": True, "score": 3, "ready": False,
                 "curr_x": 300.0, "curr_dist": 900.0, "target_x": 300.0, "target_dist": 900.0,
                 "target_y": 0, "curr_y": 0, "target_rot": 0, "curr_rot": 0}
        client.remote_players["o"] = other
        self.app.mp_client = client
        self.assertEqual(await self.play(120, multiplayer=True, spectate=True), "exit")   # watcher
        late = multiplayer.GameClient("sid", "tester")
        late.client_id = "me2"
        late.remote_players["o"] = dict(other)
        self.app.mp_client = late
        self.assertEqual(await self.play(300, multiplayer=True, start_height=900.0), "exit")  # latecomer, now playing


if __name__ == "__main__":
    unittest.main()
