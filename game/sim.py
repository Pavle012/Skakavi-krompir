"""Deterministic, pygame-free simulation of a Skakavi Krompir run.

This module is shared by the game client (which renders the state) and by the
score server (which re-simulates submitted replays to verify scores), so it must
never import pygame, touch the filesystem at import time, use the global
``random`` module or depend on wall-clock time.

World model (all coordinates are logical pixels in an 800x600 playfield):

* The potato sits at a fixed ``PLAYER_X`` and only moves vertically.
* The world scrolls left; ``scroll`` starts positive and decreases.
* One simulation step is ``1/60`` s.  Rendering may run at any frame rate.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Optional

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------
WIDTH = 800
HEIGHT = 600
SPRITE_W = 2360 // 30  # 78
SPRITE_H = 1745 // 30  # 58
PLAYER_X = 100.0
PIPE_W = 50
STEP = 1.0 / 60.0
START_SCROLL = 500.0
PICKUP_SIZE = 30
TIME_ATTACK_SECONDS = 60.0
MAX_STEPS = 60 * 60 * 30  # 30 minutes of play; hard cap for verification

# Hitbox: an ellipse slightly smaller than the sprite, independent of the
# (customisable) potato image so that skins are purely cosmetic.
HIT_A = 33.0
HIT_B = 24.0

GAME_MODES = ("Classic", "Time Attack", "Zen")
RANKED_MODES = ("Classic", "Time Attack")

# Defaults for the physics knobs.  Ranked runs must use exactly these values.
DEFAULT_SPEED = 2
DEFAULT_JUMP = 12
DEFAULT_SPEED_INCREASE = 3.0

SPEED_RANGE = (1, 20)
JUMP_RANGE = (1, 30)
INCREASE_RANGE = (0.0, 20.0)

DEFAULT_POWERUP_TYPES: list[dict[str, Any]] = [
    {"id": "score_bonus_small", "name": "Small Score Bonus", "color": [255, 215, 0],
     "rarity": 50, "effect": "score", "value": 5, "duration": 0},
    {"id": "score_bonus_large", "name": "Large Score Bonus", "color": [255, 140, 0],
     "rarity": 20, "effect": "score", "value": 25, "duration": 0},
    {"id": "invincibility", "name": "Invincibility", "color": [0, 255, 255],
     "rarity": 10, "effect": "invincibility", "value": 0, "duration": 8},
    {"id": "speed_boost", "name": "Speed Boost", "color": [255, 0, 0],
     "rarity": 15, "effect": "speed", "value": 1.7, "duration": 5},
    {"id": "slow_motion", "name": "Slow Motion", "color": [0, 0, 255],
     "rarity": 15, "effect": "speed", "value": 0.5, "duration": 5},
]


@dataclass(frozen=True)
class Preset:
    """Difficulty preset: how tight, how heavy and how fast the world gets."""

    gap: int            # vertical gap between the pipes
    spacing: int        # horizontal distance between pipe columns
    speed_delta: float  # added to the base scroll speed
    gravity: float      # per-step downward acceleration
    ramp: float         # multiplier for the speed ramp every 10 points
    swing_chance: float  # chance of a big vertical gap shift


DIFFICULTIES: dict[str, Preset] = {
    "Easy": Preset(gap=400, spacing=400, speed_delta=-1, gravity=0.45, ramp=0.6, swing_chance=0.05),
    "Normal": Preset(gap=300, spacing=300, speed_delta=0, gravity=0.50, ramp=1.0, swing_chance=0.12),
    "Hard": Preset(gap=200, spacing=250, speed_delta=1, gravity=0.55, ramp=1.3, swing_chance=0.18),
}


def load_powerup_types(assets_dir: Optional[str]) -> list[dict[str, Any]]:
    """Load powerup definitions from ``assets/powerups.json`` (or defaults)."""
    if assets_dir:
        path = os.path.join(assets_dir, "powerups.json")
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, list) and data:
                return data
        except (OSError, ValueError):
            pass
    return [dict(p) for p in DEFAULT_POWERUP_TYPES]


# --------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------
def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


@dataclass
class RunConfig:
    """Everything (besides the inputs) that determines the outcome of a run."""

    seed: int
    difficulty: str = "Normal"
    game_mode: str = "Classic"
    base_speed: float = DEFAULT_SPEED
    jump_velocity: float = DEFAULT_JUMP
    speed_increase: float = DEFAULT_SPEED_INCREASE

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "difficulty": self.difficulty,
            "game_mode": self.game_mode,
            "base_speed": self.base_speed,
            "jump_velocity": self.jump_velocity,
            "speed_increase": self.speed_increase,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any], seed: Optional[int] = None) -> "RunConfig":
        """Build a validated config; unknown/invalid values fall back to defaults."""
        difficulty = data.get("difficulty", "Normal")
        if difficulty not in DIFFICULTIES:
            difficulty = "Normal"
        mode = data.get("game_mode", "Classic")
        if mode not in GAME_MODES:
            mode = "Classic"

        def num(key: str, default: float, lo: float, hi: float) -> float:
            try:
                value = float(data.get(key, default))
            except (TypeError, ValueError):
                return default
            if not math.isfinite(value):
                return default
            return _clamp(value, lo, hi)

        return cls(
            seed=int(data.get("seed", 0) if seed is None else seed),
            difficulty=difficulty,
            game_mode=mode,
            base_speed=num("base_speed", DEFAULT_SPEED, *SPEED_RANGE),
            jump_velocity=num("jump_velocity", DEFAULT_JUMP, *JUMP_RANGE),
            speed_increase=num("speed_increase", DEFAULT_SPEED_INCREASE, *INCREASE_RANGE),
        )

    @classmethod
    def standard(cls, seed: int, difficulty: str = "Normal", game_mode: str = "Classic") -> "RunConfig":
        """A config with default physics (eligible for the public leaderboard)."""
        return cls(seed=seed, difficulty=difficulty, game_mode=game_mode)

    @property
    def preset(self) -> Preset:
        return DIFFICULTIES[self.difficulty]

    def has_default_physics(self) -> bool:
        return (
            self.base_speed == DEFAULT_SPEED
            and self.jump_velocity == DEFAULT_JUMP
            and self.speed_increase == DEFAULT_SPEED_INCREASE
        )

    def is_ranked(self) -> bool:
        return self.game_mode in RANKED_MODES and self.has_default_physics()


def daily_seed(day: date | str) -> int:
    """Seed shared by every player for the given calendar day (UTC)."""
    text = day.isoformat() if isinstance(day, date) else str(day)
    digest = hashlib.sha256(("skakavi-daily-" + text).encode()).hexdigest()
    return int(digest[:8], 16)


def pipe_color(seed: int) -> tuple[int, int, int]:
    """Cosmetic pipe colour for a seed: fully random on purpose (some runs are harder to read)."""
    rng = random.Random(seed ^ 0x5EED)
    return rng.randint(0, 255), rng.randint(0, 255), rng.randint(0, 255)


def utc_today() -> date:
    return datetime.now(UTC).date()


# --------------------------------------------------------------------------
# Collision geometry (pure math, platform independent)
# --------------------------------------------------------------------------
def _point_segment_dist_sq(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    length_sq = dx * dx + dy * dy
    if length_sq == 0.0:
        return (px - ax) ** 2 + (py - ay) ** 2
    t = ((px - ax) * dx + (py - ay) * dy) / length_sq
    t = _clamp(t, 0.0, 1.0)
    cx, cy = ax + t * dx, ay + t * dy
    return (px - cx) ** 2 + (py - cy) ** 2


def ellipse_hits_rect(
    cx: float, cy: float, a: float, b: float, angle_deg: float,
    x0: float, y0: float, x1: float, y1: float,
) -> bool:
    """Does an ellipse (rotated ``angle_deg`` counter-clockwise on screen) overlap an AABB?

    The ellipse is mapped to the unit circle; the rectangle becomes a convex
    parallelogram and we test circle-vs-polygon.
    """
    theta = -math.radians(angle_deg)
    cos_t = round(math.cos(theta), 12)
    sin_t = round(math.sin(theta), 12)
    pts = []
    for px, py in ((x0, y0), (x1, y0), (x1, y1), (x0, y1)):
        dx, dy = px - cx, py - cy
        lx = dx * cos_t + dy * sin_t
        ly = -dx * sin_t + dy * cos_t
        pts.append((lx / a, ly / b))

    # Origin inside the polygon?
    sign = 0
    inside = True
    for i in range(4):
        ax_, ay_ = pts[i]
        bx_, by_ = pts[(i + 1) % 4]
        cross = ax_ * by_ - ay_ * bx_
        if cross != 0.0:
            s = 1 if cross > 0 else -1
            if sign == 0:
                sign = s
            elif s != sign:
                inside = False
                break
    if inside:
        return True

    for i in range(4):
        ax_, ay_ = pts[i]
        bx_, by_ = pts[(i + 1) % 4]
        if _point_segment_dist_sq(0.0, 0.0, ax_, ay_, bx_, by_) <= 1.0:
            return True
    return False


def potato_angle(velocity: float) -> float:
    """Visual/collision tilt of the potato in degrees (positive = nose up)."""
    return max(min(velocity * -2.5, 30.0), -90.0)


# --------------------------------------------------------------------------
# World generation
# --------------------------------------------------------------------------
@dataclass
class Pipe:
    x: float            # world x of the left edge
    gap_center: float
    gap: float

    @property
    def top_bottom(self) -> float:
        return self.gap_center - self.gap / 2

    @property
    def bottom_top(self) -> float:
        return self.gap_center + self.gap / 2


@dataclass
class Pickup:
    x: float            # world x of the left edge
    y: float            # top edge
    type_data: dict[str, Any]
    taken: bool = False

    @property
    def color(self) -> tuple[int, int, int]:
        c = self.type_data.get("color", (255, 255, 255))
        return (int(c[0]), int(c[1]), int(c[2]))


class World:
    """Lazily generated, fully deterministic sequence of pipes and pickups."""

    FIRST_PIPE_X = 100.0
    EDGE_MARGIN = 40
    MAX_GAP_SHIFT = 260
    SWING_MIN_INDEX = 6

    def __init__(self, cfg: RunConfig, powerup_types: list[dict[str, Any]]):
        self.cfg = cfg
        self.preset = cfg.preset
        self.powerup_types = powerup_types
        self.rng = random.Random(cfg.seed)
        self.pipes: list[Pipe] = []
        self.pickups: list[Pickup] = []
        self._prev_center = HEIGHT / 2

    def ensure(self, right_world_x: float) -> None:
        """Generate pipes until the world is filled up to ``right_world_x``."""
        while not self.pipes or self.pipes[-1].x < right_world_x:
            self._generate_next()

    def _pick_powerup(self) -> Optional[dict[str, Any]]:
        if not self.powerup_types:
            return None
        total = sum(p.get("rarity", 10) for p in self.powerup_types)
        r = self.rng.uniform(0, total)
        acc = 0.0
        for p in self.powerup_types:
            acc += p.get("rarity", 10)
            if r <= acc:
                return p
        return self.powerup_types[-1]

    def _generate_next(self) -> None:
        index = len(self.pipes)
        preset = self.preset
        x = self.FIRST_PIPE_X + index * preset.spacing
        half = preset.gap / 2

        offset = self.rng.randint(-100, 100)
        swing_roll = self.rng.random()
        if index >= self.SWING_MIN_INDEX and swing_roll < preset.swing_chance:
            offset = self.rng.choice((-1, 1)) * self.rng.randint(150, 200)
        center = HEIGHT / 2 + offset
        center = _clamp(center, self._prev_center - self.MAX_GAP_SHIFT, self._prev_center + self.MAX_GAP_SHIFT)
        center = _clamp(center, half + self.EDGE_MARGIN, HEIGHT - half - self.EDGE_MARGIN)
        self._prev_center = center
        self.pipes.append(Pipe(x=x, gap_center=center, gap=float(preset.gap)))

        chance = 0.5 if self.cfg.game_mode == "Zen" else 0.3
        if self.rng.random() < chance:
            ptype = self._pick_powerup()
            if ptype is not None:
                self.pickups.append(
                    Pickup(x=x + (PIPE_W - PICKUP_SIZE) / 2, y=center - PICKUP_SIZE / 2, type_data=ptype)
                )


# --------------------------------------------------------------------------
# The run
# --------------------------------------------------------------------------
@dataclass
class StepEvents:
    """What happened during one simulation step (for sounds/particles/UI)."""

    jumped: bool = False
    scored: bool = False
    pickups: list[dict[str, Any]] = field(default_factory=list)
    died: Optional[str] = None  # "pipe" | "bounds" | "time" | "quit"


class Run:
    """Mutable state of one run; advance it with :meth:`step`."""

    def __init__(self, cfg: RunConfig, powerup_types: Optional[list[dict[str, Any]]] = None):
        self.cfg = cfg
        self.preset = cfg.preset
        self.world = World(cfg, powerup_types if powerup_types is not None else DEFAULT_POWERUP_TYPES)

        self.y = float(HEIGHT // 2)
        self.vy = 0.0
        self.scroll = START_SCROLL
        self.speed = float(cfg.base_speed + self.preset.speed_delta)
        self.speed_cap = max(self.speed, self.speed * 2.5)
        self.speed_step = cfg.speed_increase * 0.1 * self.preset.ramp
        self.ramp_level = 0

        self.pipes_passed = 0
        self.bonus_points = 0
        self.steps = 0
        self.sim_time = 0.0
        self.time_left = TIME_ATTACK_SECONDS
        self.effects: dict[str, dict[str, float]] = {}
        self.pickups_collected = 0

        self.dead = False
        self.dead_reason: Optional[str] = None

        self.prev_y = self.y
        self.prev_scroll = self.scroll
        self.world.ensure(-self.scroll + WIDTH + 200)

    # ----- derived values -----
    @property
    def points(self) -> int:
        return self.pipes_passed + self.bonus_points

    @property
    def angle(self) -> float:
        return potato_angle(self.vy)

    @property
    def center(self) -> tuple[float, float]:
        return PLAYER_X + SPRITE_W / 2, self.y + SPRITE_H / 2

    def effect_active(self, name: str) -> bool:
        return name in self.effects

    def effect_value(self, name: str, default: float = 1.0) -> float:
        eff = self.effects.get(name)
        return eff["value"] if eff else default

    # ----- stepping -----
    def step(self, jump: bool = False, k: float = 1.0) -> StepEvents:
        """Advance by ``k`` fixed steps' worth of time (``k`` is 1.0 for normal play)."""
        ev = StepEvents()
        if self.dead:
            return ev

        self.prev_y = self.y
        self.prev_scroll = self.scroll
        zen = self.cfg.game_mode == "Zen"

        if jump:
            self.vy = -float(self.cfg.jump_velocity)
            ev.jumped = True

        self.vy += self.preset.gravity * k
        self.y += self.vy * k

        if zen:  # Zen: the potato bounces softly inside the playfield
            floor = HEIGHT - SPRITE_H
            if self.y > floor:
                self.y, self.vy = float(floor), 0.0
            elif self.y < 0:
                self.y, self.vy = 0.0, 0.0

        multiplier = self.effect_value("speed", 1.0) if self.effect_active("speed") else 1.0
        self.scroll -= self.speed * multiplier * k
        self.world.ensure(-self.scroll + WIDTH + 200)

        self.steps += 1
        self.sim_time += k * STEP

        passed = 0 if self.scroll > 0 else int(-self.scroll // self.preset.spacing + 1)
        if passed > self.pipes_passed:
            self.pipes_passed = passed
            ev.scored = True
        self._update_ramp()

        self._collect_pickups(ev)
        self._expire_effects()

        if not zen:
            if self.cfg.game_mode == "Time Attack":
                self.time_left -= k * STEP
            ev.died = self._check_death()
            if ev.died:
                self.dead, self.dead_reason = True, ev.died
        return ev

    def force_end(self, reason: str = "quit") -> None:
        """End the run manually (used by Zen mode's 'finish run')."""
        if not self.dead:
            self.dead, self.dead_reason = True, reason

    # ----- internals -----
    def _update_ramp(self) -> None:
        level = self.points // 10
        while self.ramp_level < level:
            self.ramp_level += 1
            self.speed = min(self.speed_cap, self.speed + self.speed_step)

    def _bounding_half_extents(self) -> tuple[float, float]:
        a = math.radians(self.angle)
        c, s = abs(math.cos(a)), abs(math.sin(a))
        return (SPRITE_W * c + SPRITE_H * s) / 2, (SPRITE_W * s + SPRITE_H * c) / 2

    def _collect_pickups(self, ev: StepEvents) -> None:
        cx, cy = self.center
        hw, hh = self._bounding_half_extents()
        for p in self.world.pickups:
            if p.taken:
                continue
            sx = p.x + self.scroll
            if sx > WIDTH + 100:
                break  # pickups are generated in increasing x order
            if sx + PICKUP_SIZE < -50:
                continue
            if (cx - hw < sx + PICKUP_SIZE and cx + hw > sx
                    and cy - hh < p.y + PICKUP_SIZE and cy + hh > p.y):
                p.taken = True
                effect = self._apply_pickup(p)
                ev.pickups.append(effect)

    def _apply_pickup(self, p: Pickup) -> dict[str, Any]:
        t = p.type_data
        effect_type = t.get("effect")
        value = t.get("value", 0)
        duration = float(t.get("duration", 0))
        self.pickups_collected += 1
        if effect_type == "score":
            self.bonus_points += int(value)
        if duration > 0:
            self.effects[str(effect_type)] = {"end": self.sim_time + duration, "value": float(value)}
        return {
            "type": effect_type, "value": value, "duration": duration,
            "x": p.x + self.scroll, "y": p.y,
        }

    def _expire_effects(self) -> None:
        for name in [n for n, e in self.effects.items() if self.sim_time > e["end"]]:
            del self.effects[name]

    def _check_death(self) -> Optional[str]:
        if self.y > HEIGHT or self.y < 0:
            return "bounds"
        if self.cfg.game_mode == "Time Attack" and self.time_left <= 0:
            self.time_left = 0.0
            return "time"
        if self.effect_active("invincibility"):
            return None
        return "pipe" if self._hits_pipe() else None

    def _hits_pipe(self) -> bool:
        cx, cy = self.center
        angle = self.angle
        for pipe in self.world.pipes:
            sx = pipe.x + self.scroll
            if sx > WIDTH + 100:
                break
            if sx + PIPE_W < -100:
                continue
            if ellipse_hits_rect(cx, cy, HIT_A, HIT_B, angle, sx, -1000.0, sx + PIPE_W, pipe.top_bottom):
                return True
            if ellipse_hits_rect(cx, cy, HIT_A, HIT_B, angle, sx, pipe.bottom_top, sx + PIPE_W, 3000.0):
                return True
        return False

    # ----- rendering helpers -----
    def visible_pipes(self) -> Iterable[Pipe]:
        for pipe in self.world.pipes:
            sx = pipe.x + self.scroll
            if sx > WIDTH + 100:
                break
            if sx + PIPE_W >= -100:
                yield pipe

    def visible_pickups(self) -> Iterable[Pickup]:
        for p in self.world.pickups:
            sx = p.x + self.scroll
            if sx > WIDTH + 100:
                break
            if not p.taken and sx + PICKUP_SIZE >= -50:
                yield p


# --------------------------------------------------------------------------
# Whole-run helpers (used by the server and by tests)
# --------------------------------------------------------------------------
@dataclass
class RunResult:
    points: int
    steps: int
    reason: Optional[str]
    pickups: int
    finished: bool  # the run ended by dying (not by hitting the step cap)


def simulate(
    cfg: RunConfig,
    jump_steps: Iterable[int],
    powerup_types: Optional[list[dict[str, Any]]] = None,
    max_steps: int = MAX_STEPS,
) -> RunResult:
    """Replay ``jump_steps`` (indices of steps on which the player jumped).

    After the last recorded input the potato is simply left to fall.
    """
    run = Run(cfg, powerup_types)
    jumps = sorted(set(int(j) for j in jump_steps))
    ji = 0
    while not run.dead and run.steps < max_steps:
        jump = False
        if ji < len(jumps) and jumps[ji] == run.steps:
            jump = True
            ji += 1
        run.step(jump)
    return RunResult(
        points=run.points, steps=run.steps, reason=run.dead_reason,
        pickups=run.pickups_collected, finished=run.dead,
    )
