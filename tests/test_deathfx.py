import unittest

from game import deathfx, sim
from shared import web


@unittest.skipIf(web.IS_WEB, "the browser animation has no collisions")
class RestingPotatoTests(unittest.TestCase):
    def test_landing_on_a_pillar_still_ends_the_animation(self):
        run = sim.Run(sim.RunConfig(seed=1))
        pipe = next(iter(run.visible_pipes()))
        center = (pipe.x + run.scroll + sim.PIPE_W / 2, pipe.bottom_top - sim.SPRITE_H / 2 - 6)
        tumble = deathfx.PymunkTumble(run, (sim.SPRITE_W, sim.SPRITE_H), center, 0.0)
        tumble.body.velocity = (0, 0)
        tumble.body.angle = 0
        tumble.body.angular_velocity = 0
        for _ in range(int(deathfx.MAX_SECONDS * 60) + 10):
            tumble.update(1 / 60)
            if tumble.finished:
                break
        self.assertTrue(tumble.finished)
        self.assertLess(tumble.center[1], sim.HEIGHT)  # it really was lying on the pillar, not falling
        self.assertLess(tumble.age, deathfx.MAX_SECONDS)


if __name__ == "__main__":
    unittest.main()
