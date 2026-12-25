"""The classic death animation: the potato tumbles off the pipes (pymunk physics)."""

import math
import random

from game import sim
from shared import web

if not web.IS_WEB:
    import pymunk

_rng = random.Random()
PHYSICS_STEP = 1 / 480

# The potato can land on a pillar and stay there, so "it fell off the screen" cannot be the only way out.
REST_SPEED = 5.0       # px/s
REST_SPIN = 0.3        # rad/s
REST_SECONDS = 0.75    # lying still this long ends the animation
MAX_SECONDS = 5.0      # and nothing keeps it going longer than this (a normal fall takes under 3 s)


class PymunkTumble:
    def __init__(self, run: sim.Run, sprite_size: tuple[int, int], center: tuple[float, float], angle_deg: float):
        self.space = pymunk.Space()
        self.space.gravity = (0, 1000)
        self.space.iterations = 20
        self.space.sleep_time_threshold = math.inf
        self.accumulator = 0.0
        self.age = 0.0
        self.resting = 0.0

        for pipe in run.visible_pipes():
            x = pipe.x + run.scroll
            for top, bottom in ((-600.0, pipe.top_bottom), (pipe.bottom_top, float(sim.HEIGHT + 600))):
                body = pymunk.Body(body_type=pymunk.Body.STATIC)
                body.position = (x + sim.PIPE_W / 2, (top + bottom) / 2)
                shape = pymunk.Poly.create_box(body, (sim.PIPE_W, bottom - top))
                shape.friction, shape.elasticity = 0.2, 0.5
                self.space.add(body, shape)

        moment = pymunk.moment_for_box(1, sprite_size)
        self.body = pymunk.Body(1, moment)
        self.body.position = center
        self.body.velocity = (_rng.uniform(120, 180), max(run.vy * 60, 120))
        self.body.angle = -math.radians(angle_deg)
        self.body.angular_velocity = _rng.choice((-1, 1)) * _rng.uniform(6, 10)
        shape = pymunk.Poly.create_box(self.body, sprite_size, radius=5)
        shape.friction, shape.elasticity = 0.2, 0.6
        self.space.add(self.body, shape)

    def update(self, dt: float) -> None:
        self.accumulator += min(dt, 0.1)
        while self.accumulator >= PHYSICS_STEP:
            self.space.step(PHYSICS_STEP)
            self.accumulator -= PHYSICS_STEP
            self.age += PHYSICS_STEP
            still = self.body.velocity.length < REST_SPEED and abs(self.body.angular_velocity) < REST_SPIN
            self.resting = self.resting + PHYSICS_STEP if still else 0.0

    @property
    def center(self) -> tuple[float, float]:
        return self.body.position.x, self.body.position.y

    @property
    def angle(self) -> float:
        return -math.degrees(self.body.angle)

    @property
    def finished(self) -> bool:
        return (self.body.position.y > sim.HEIGHT + 100
                or self.resting >= REST_SECONDS or self.age >= MAX_SECONDS)


class SimpleTumble:
    """Browser version without a physics engine: the potato is knocked up, spins and falls off screen."""

    def __init__(self, run: sim.Run, sprite_size: tuple[int, int], center: tuple[float, float], angle_deg: float):
        self.x, self.y = center
        self.vx, self.vy = _rng.uniform(100, 160), -350.0
        self.angle = angle_deg
        self.spin = _rng.choice((-1, 1)) * _rng.uniform(360, 560)

    def update(self, dt: float) -> None:
        dt = min(dt, 0.1)
        self.vy += 1400 * dt
        self.x += self.vx * dt
        self.y += self.vy * dt
        self.angle += self.spin * dt

    @property
    def center(self) -> tuple[float, float]:
        return self.x, self.y

    @property
    def finished(self) -> bool:
        return self.y > sim.HEIGHT + 100


DeathTumble = SimpleTumble if web.IS_WEB else PymunkTumble
