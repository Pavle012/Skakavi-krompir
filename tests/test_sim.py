import unittest

from game import sim
from tests.helpers import bot_inputs


class CollisionTests(unittest.TestCase):
    def test_ellipse_vs_rect_extents(self):
        hit = sim.ellipse_hits_rect
        self.assertTrue(hit(100, 100, 33, 24, 0, 90, 90, 110, 110))        # centre inside
        self.assertTrue(hit(100, 100, 33, 24, 0, 130, 0, 180, 300))        # reaches x = 133
        self.assertFalse(hit(100, 100, 33, 24, 0, 134, 0, 180, 300))
        self.assertTrue(hit(100, 100, 33, 24, 0, 0, 123, 300, 300))        # reaches y = 124
        self.assertFalse(hit(100, 100, 33, 24, 0, 0, 125, 300, 300))

    def test_rotation_swaps_the_axes(self):
        hit = sim.ellipse_hits_rect
        self.assertFalse(hit(100, 100, 33, 24, 90, 125, 0, 180, 300))
        self.assertTrue(hit(100, 100, 33, 24, 90, 123, 0, 180, 300))

    def test_far_away_never_hits(self):
        self.assertFalse(sim.ellipse_hits_rect(100, 100, 33, 24, 17, 400, 0, 450, 600))


class DeterminismTests(unittest.TestCase):
    def test_same_seed_same_world(self):
        a = sim.World(sim.RunConfig.standard(42), sim.DEFAULT_POWERUP_TYPES)
        b = sim.World(sim.RunConfig.standard(42), sim.DEFAULT_POWERUP_TYPES)
        a.ensure(5000)
        b.ensure(5000)
        self.assertEqual([(p.x, p.gap_center) for p in a.pipes], [(p.x, p.gap_center) for p in b.pipes])
        self.assertEqual([(p.x, p.y, p.type_data["id"]) for p in a.pickups],
                         [(p.x, p.y, p.type_data["id"]) for p in b.pickups])

    def test_world_generation_is_independent_of_lookahead(self):
        a = sim.World(sim.RunConfig.standard(7), sim.DEFAULT_POWERUP_TYPES)
        a.ensure(3000)
        b = sim.World(sim.RunConfig.standard(7), sim.DEFAULT_POWERUP_TYPES)
        for x in range(0, 3001, 100):
            b.ensure(x)
        n = min(len(a.pipes), len(b.pipes))
        self.assertEqual([p.gap_center for p in a.pipes[:n]], [p.gap_center for p in b.pipes[:n]])

    def test_gaps_stay_on_screen_and_reachable(self):
        for diff in sim.DIFFICULTIES:
            world = sim.World(sim.RunConfig.standard(3, diff), sim.DEFAULT_POWERUP_TYPES)
            world.ensure(60000)
            prev = None
            for pipe in world.pipes:
                self.assertGreaterEqual(pipe.top_bottom, world.EDGE_MARGIN - 1e-9)
                self.assertLessEqual(pipe.bottom_top, sim.HEIGHT - world.EDGE_MARGIN + 1e-9)
                if prev is not None:
                    self.assertLessEqual(abs(pipe.gap_center - prev), world.MAX_GAP_SHIFT + 1e-9)
                prev = pipe.gap_center

    def test_replaying_inputs_reproduces_the_run(self):
        for diff in sim.DIFFICULTIES:
            cfg = sim.RunConfig.standard(12345, diff)
            jumps, live = bot_inputs(cfg, max_points=10)
            res = sim.simulate(cfg, jumps)
            self.assertEqual((res.points, res.steps, res.reason), (live.points, live.steps, live.dead_reason))
            self.assertTrue(res.finished)

    def test_no_input_falls_out_quickly(self):
        res = sim.simulate(sim.RunConfig.standard(1), [])
        self.assertEqual(res.points, 0)
        self.assertEqual(res.reason, "bounds")


class RulesTests(unittest.TestCase):
    def test_speed_ramp_is_capped(self):
        run = sim.Run(sim.RunConfig.standard(1), sim.DEFAULT_POWERUP_TYPES)
        run.bonus_points = 100000
        run._update_ramp()
        self.assertEqual(run.speed, run.speed_cap)

    def test_score_pickups_are_not_overwritten(self):
        run = sim.Run(sim.RunConfig.standard(1), sim.DEFAULT_POWERUP_TYPES)
        run.bonus_points = 25
        run.step(False)
        self.assertGreaterEqual(run.points, 25)

    def test_time_attack_ends_after_a_minute(self):
        cfg = sim.RunConfig.standard(11, game_mode="Time Attack")
        run = sim.Run(cfg, sim.DEFAULT_POWERUP_TYPES)
        run.effects["invincibility"] = {"end": 1e9, "value": 0}
        while not run.dead and run.steps < 10000:
            run.step(run.y > 300 and run.vy > -2)
        self.assertEqual(run.dead_reason, "time")
        self.assertAlmostEqual(run.sim_time, sim.TIME_ATTACK_SECONDS, delta=0.05)

    def test_zen_never_dies_on_its_own(self):
        run = sim.Run(sim.RunConfig.standard(2, game_mode="Zen"), sim.DEFAULT_POWERUP_TYPES)
        for _ in range(1500):
            run.step(False)
        self.assertFalse(run.dead)
        self.assertLessEqual(run.y, sim.HEIGHT - sim.SPRITE_H)

    def test_difficulty_changes_the_gap(self):
        gaps = {d: sim.World(sim.RunConfig.standard(1, d), []).preset.gap for d in sim.DIFFICULTIES}
        self.assertGreater(gaps["Easy"], gaps["Normal"])
        self.assertGreater(gaps["Normal"], gaps["Hard"])


class ConfigTests(unittest.TestCase):
    def test_from_dict_clamps_and_defaults(self):
        cfg = sim.RunConfig.from_dict({"difficulty": "Insane", "base_speed": 9999, "jump_velocity": "nan",
                                       "game_mode": "??"}, seed=5)
        self.assertEqual(cfg.difficulty, "Normal")
        self.assertEqual(cfg.game_mode, "Classic")
        self.assertEqual(cfg.base_speed, sim.SPEED_RANGE[1])
        self.assertEqual(cfg.jump_velocity, sim.DEFAULT_JUMP)

    def test_ranked_requires_default_physics(self):
        self.assertTrue(sim.RunConfig.standard(1).is_ranked())
        self.assertFalse(sim.RunConfig(seed=1, jump_velocity=20).is_ranked())
        self.assertFalse(sim.RunConfig(seed=1, game_mode="Zen").is_ranked())

    def test_daily_seed_is_stable_and_differs_per_day(self):
        self.assertEqual(sim.daily_seed("2026-12-05"), sim.daily_seed("2026-12-05"))
        self.assertNotEqual(sim.daily_seed("2026-12-05"), sim.daily_seed("2026-12-06"))

    def test_pipe_colour_is_deterministic(self):
        self.assertEqual(sim.pipe_color(99), sim.pipe_color(99))


if __name__ == "__main__":
    unittest.main()
