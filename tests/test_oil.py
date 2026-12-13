import asyncio
import os
import tempfile
import unittest

from game import oil


class TestOil(unittest.TestCase):
    def test_level_is_deterministic_and_reachable(self):
        for seed in range(50):
            a, b = oil.Level(seed), oil.Level(seed)
            a.ensure(20000)
            b.ensure(20000)
            self.assertEqual(a.platforms, b.platforms)
            for low, high in zip(a.platforms[1:], a.platforms[2:]):
                self.assertLessEqual(high.y - low.y, oil.ROW_MAX)
                self.assertLessEqual(abs(high.x - low.x) - (high.w + low.w) / 2, oil.MAX_GAP + 0.01)

    def test_every_next_platform_can_be_climbed_to(self):
        for seed in range(8):
            level = oil.Level(seed)
            level.ensure(5000)
            for low, high in zip(level.platforms[1:50], level.platforms[2:51]):
                self.assertTrue(self._can_hop(seed, level, low, high), (seed, low, high))

    @staticmethod
    def _can_hop(seed, level, low, high):
        for start in (-0.5, -0.25, 0.0, 0.25, 0.5):
            for wait in (0, 30, 60, 90, 120, 180):
                climb = oil.Climb(seed)
                climb.level = level
                climb.steps = wait
                climb.x = min(max(low.center(wait) + start * low.w, oil.HALF_W), oil.WIDTH - oil.HALF_W)
                climb.y, climb.ground, climb.oil = low.y, low, -10_000.0
                for n in range(70):
                    dx = high.center(climb.steps) - climb.x
                    climb.step((dx > 8) - (dx < -8), n == 0)
                    climb.oil = -10_000.0
                    landed = climb.ground is not None and climb.ground.y >= high.y
                    if landed or climb.y >= high.y and climb.vy >= oil.JUMP:
                        return True
        return False

    def test_standing_still_gets_fried(self):
        climb = oil.Climb(1)
        for _ in range(3600):
            climb.step()
        self.assertTrue(climb.dead)

    def test_jump_and_wall_jump(self):
        climb = oil.Climb(1)
        self.assertTrue(climb.step(jump=True).jumped)
        climb.x, climb.y, climb.ground, climb.coyote = oil.HALF_W, 40.0, None, 0
        climb.step(-1)
        self.assertEqual(climb.wall, -1)
        self.assertTrue(climb.step(jump=True).jumped)
        self.assertGreater(climb.vx, 0)


class TestRounds(unittest.TestCase):
    def test_last_potato_wins_and_three_take_the_match(self):
        os.environ.setdefault("SKAKAVI_DB", os.path.join(tempfile.mkdtemp(), "t.db"))
        import server

        class Socket:
            def __init__(self):
                self.got = []

            async def send_json(self, packet):
                self.got.append(packet)

        async def run():
            session = server.MultiplayerSession("s", "a", "k")
            one, two = Socket(), Socket()
            first, second = session.add_player(one), session.add_player(two)
            session.mode = "oil"
            for _ in range(3):
                await session.start_game()
                await session.check_round()
                session.players[second]["alive"] = False
                await session.check_round()
                await session.check_round()
            self.assertEqual(session.players[first]["wins"], 3)
            overs = [p for p in two.got if p["type"] == "round_over"]
            self.assertEqual([p["match"] for p in overs], [False, False, True])
            await session.start_game()
            self.assertEqual(session.players[first]["wins"], 0)

        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
