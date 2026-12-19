"""Rising Oil: climb out of the deep fryer.

Pure, deterministic simulation (no pygame, no global random, no wall clock) at 60 Hz.  Coordinates: ``x`` runs
across the fryer (0..WIDTH, the potato's centre), ``y`` is the height of the potato's feet and grows *upwards*.
The same seed always builds the same level, so everyone in a lobby climbs the same one.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Optional

STEP = 1 / 60
WIDTH = 600.0
HALF_W = 24.0            # potato half width
BODY_H = 48.0
RUN_SPEED = 5.0
JUMP = 13.0
BOUNCE = 18.0
ROCKET = 24.0
GRAVITY = 0.6
MAX_FALL = 13.0
WALL_JUMP = 12.5
WALL_KICK = 6.0
WALL_SLIDE = 3.0
ROW_MIN, ROW_MAX = 80, 105   # a normal jump reaches about 140 px
MAX_GAP = 120.0              # widest empty space between one platform and the next
OIL_START = -220.0
OIL_DELAY = 180              # steps before the oil starts rising
CATCH_UP = 300.0             # this far behind the leader, a pickup is always a rocket
GREASE_STEPS = 300
SABOTAGE = ("grease", "ink", "surge")
SURGE_PX = 70.0
PX_PER_METRE = 50


@dataclass
class Platform:
    index: int
    x: float             # centre (for moving platforms: centre of the path)
    y: float
    w: float
    kind: str            # normal | crumble | butter | bouncy | moving
    phase: float = 0.0
    swing: float = 0.0
    pickup: Optional[str] = None   # "rocket" | "shield" | "sabotage"

    def center(self, step: int) -> float:
        if self.kind != "moving":
            return self.x
        return self.x + math.sin(step * 0.025 + self.phase) * self.swing


class Level:
    def __init__(self, seed: int):
        self._rng = random.Random(seed)
        self.platforms = [Platform(0, WIDTH / 2, 0.0, WIDTH, "normal")]

    def ensure(self, height: float) -> None:
        while self.platforms[-1].y < height:
            self._next()

    def _next(self) -> None:
        rng, prev = self._rng, self.platforms[-1]
        index = len(self.platforms)
        y = prev.y + rng.randint(ROW_MIN, ROW_MAX)
        hard = min(1.0, index / 120)
        w = rng.uniform(120, 170) - 50 * hard
        prev_w = 0.0 if index == 1 else prev.w
        reach = MAX_GAP + (prev_w + w) / 2
        low, high = max(w / 2, prev.x - reach), min(WIDTH - w / 2, prev.x + reach)
        x = rng.uniform(low, high)
        kind = "normal"
        if index > 4 and rng.random() < 0.25 + 0.35 * hard:
            kind = rng.choice(("crumble", "butter", "bouncy", "moving"))
        swing = 0.0
        if kind == "moving":
            swing = max(0.0, min(45.0, x - w / 2, WIDTH - w / 2 - x))
        pickup = None
        if index > 3 and index % 7 == 0:
            pickup = rng.choice(("rocket", "shield", "sabotage", "sabotage"))
        self.platforms.append(Platform(index, x, y, w, kind, rng.uniform(0, math.tau), swing, pickup))


@dataclass
class Events:
    jumped: bool = False
    died: bool = False
    pickup: Optional[str] = None     # "rocket" | "shield" | "sabotage"
    attack: Optional[str] = None     # sabotage to send to the others


class Climb:
    def __init__(self, seed: int, start_y: float = 0.0):
        """``start_y`` > 0: arrive in a round that is already running, on the platform at or just below that height."""
        self.seed = seed
        self.level = Level(seed)
        self.level.ensure(max(1200.0, start_y + 1200))
        self.x, self.y = WIDTH / 2, 0.0
        self.vx = self.vy = 0.0
        self.ground: Optional[Platform] = self.level.platforms[0]
        self.wall = 0                  # -1 / 1 while touching a wall
        self.kick_steps = 0            # steering is locked briefly after a wall jump
        self.coyote = 0
        self.buffer = 0
        self.steps = 0
        self.oil = OIL_START
        self.best = 0.0
        self.dead = False
        self.shield = False
        self.grease = 0
        self.crumbling: dict[int, int] = {}   # platform index -> step it was first stood on
        self.taken: set[int] = set()
        if start_y > 0:
            start = max((p for p in self.level.platforms if p.y <= start_y), key=lambda p: p.y)
            self.x, self.y, self.ground = start.center(0), start.y, start
            self.best = self.y
            self.oil = self.y + OIL_START
            self.steps = OIL_DELAY   # the others have been climbing for a while: the oil is already rising
            self.taken.update(p.index for p in self.level.platforms if p.y <= self.y)  # no pickups below us

    @property
    def score(self) -> int:
        return int(self.best // PX_PER_METRE)

    def solid(self, p: Platform) -> bool:
        first = self.crumbling.get(p.index)
        return first is None or self.steps - first < 24

    def oil_speed(self) -> float:
        if self.steps < OIL_DELAY:
            return 0.0
        return min(3.6, 0.7 + (self.steps - OIL_DELAY) / 60 * 0.022)

    def attacked(self, kind: str) -> None:
        if kind == "grease":
            self.grease = GREASE_STEPS
        elif kind == "surge":
            self.oil += SURGE_PX

    def step(self, move: int = 0, jump: bool = False, leader: float = 0.0) -> Events:
        ev = Events()
        if self.dead:
            return ev
        self.steps += 1
        self.grease = max(0, self.grease - 1)
        self.buffer = 7 if jump else max(0, self.buffer - 1)
        self.coyote = 6 if self.ground else max(0, self.coyote - 1)

        g = self.ground
        slippery = self.grease > 0 or (g is not None and g.kind == "butter")
        if self.kick_steps:
            self.kick_steps -= 1
        else:
            grip = 0.05 if slippery else (0.4 if g else 0.25)
            self.vx += (move * RUN_SPEED - self.vx) * grip
        if g is not None and g.kind == "moving":
            self.x += g.center(self.steps) - g.center(self.steps - 1)

        if self.buffer and self.coyote:
            self.vy, self.ground, self.coyote, self.buffer = JUMP, None, 0, 0
            ev.jumped = True
        elif self.buffer and self.wall and not self.ground:
            self.vy, self.vx, self.buffer = WALL_JUMP, -self.wall * WALL_KICK, 0
            self.kick_steps = 10
            ev.jumped = True

        self.x += self.vx
        self.wall = 0
        if self.x <= HALF_W:
            self.x, self.wall = HALF_W, -1
        elif self.x >= WIDTH - HALF_W:
            self.x, self.wall = WIDTH - HALF_W, 1

        old_y = self.y
        self.vy = max(-MAX_FALL, self.vy - GRAVITY)
        if self.wall and move == self.wall and self.vy < -WALL_SLIDE:
            self.vy = -WALL_SLIDE
        self.y += self.vy
        self.ground = None
        self.level.ensure(self.y + 1200)
        if self.vy <= 0:
            self._land(old_y)
        self._collect(ev, leader)

        self.best = max(self.best, self.y)
        self.oil += self.oil_speed()
        self.oil = max(self.oil, self.best - 900)   # the oil never trails far enough to stop mattering
        if self.y < self.oil:
            if self.shield:
                self.shield = False
                self.y, self.vy = self.oil, ROCKET
            else:
                self.dead = ev.died = True
        return ev

    def _land(self, old_y: float) -> None:
        for p in reversed(self.level.platforms):
            if p.y > old_y + 0.01:
                continue
            if p.y < self.y:
                break
            if self.solid(p) and abs(self.x - p.center(self.steps)) <= p.w / 2 + HALF_W * 0.6:
                self.y = p.y
                if p.kind == "bouncy":
                    self.vy = BOUNCE
                    return
                self.vy, self.ground = 0.0, p
                if p.kind == "crumble":
                    self.crumbling.setdefault(p.index, self.steps)
                return

    def _collect(self, ev: Events, leader: float) -> None:
        for p in self.level.platforms:
            if p.pickup is None or p.index in self.taken or abs(p.y - self.y) > 60:
                continue
            if abs(self.x - p.center(self.steps)) > HALF_W + 18:
                continue
            self.taken.add(p.index)
            kind = "rocket" if leader - self.y > CATCH_UP else p.pickup
            ev.pickup = kind
            if kind == "rocket":
                self.vy, self.ground = ROCKET, None
            elif kind == "shield":
                self.shield = True
            else:
                ev.attack = SABOTAGE[(self.seed + p.index) % len(SABOTAGE)]
