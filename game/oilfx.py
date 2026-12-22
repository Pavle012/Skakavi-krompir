"""Rising Oil: visual effects only (nothing here touches the simulation in ``game/oil.py``).

The fryer gets a living oil surface (two waves, a shine, bubbles that rise and pop into droplets, boiling bursts,
steam and embers), a warm glow that grows as the oil closes in on you, and little bursts for everything that
happens: jumps and landings, pickups, rockets, shields, sabotage and the final splash.

Everything uses its own :class:`random.Random` (never the simulation's), is capped in number and thins out
under *Settings > Effects > Low*, so weak computers (a school PC in the browser, say) stay smooth.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Optional

import pygame

from game import fx, gfx

MAX_PARTICLES = 260
MAX_PARTICLES_LITE = 70

OIL_TOP = (250, 176, 36)        # the colour just under the surface
OIL_DEEP = (150, 72, 10)        # and a few hundred pixels further down
OIL_SHINE = (255, 232, 130)
DROP = (255, 205, 80)
BUBBLE = (255, 222, 130)
EMBER = (255, 140, 40)
STEAM = (235, 235, 245)
DEPTH_BANDS = 14                # how many strips the oil's colour gradient is drawn in
BAND_H = 22


@dataclass(slots=True)
class Particle:
    kind: str                   # bubble | drop | steam | ember | spark | puff | ring
    x: float
    y: float                    # anchored particles: the offset from the oil surface, not a screen position
    vx: float
    vy: float
    life: float
    max_life: float
    size: float
    color: tuple = (255, 255, 255)
    gravity: float = 0.0
    anchored: bool = False      # moves with the oil surface (bubbles, steam, embers, boiling drops)
    phase: float = 0.0

    @property
    def age(self) -> float:
        return 1.0 - self.life / self.max_life


class OilFX:
    def __init__(self, seed: Optional[int] = None):
        self.rng = random.Random(seed)   # visual only: the simulation has its own
        self.parts: list[Particle] = []
        self.t = 0.0
        self.ripple = 0.0        # 1 -> 0 after a surge: a big wave runs along the surface
        self.flash = 0.0         # 1 -> 0: the whole fryer lights up (surge, final splash)
        self.danger = 0.0        # 0..1: how close the oil is to the potato
        self.rocket = 0.0        # seconds left of the rocket's flame trail
        self._boil = 1.0
        self._acc = {"bubble": 0.0, "steam": 0.0, "ember": 0.0}
        self._layer: Optional[pygame.Surface] = None
        self._layer_key: tuple = ()

    # ------------------------------------------------------------------
    # Spawning
    # ------------------------------------------------------------------
    @property
    def cap(self) -> int:
        return MAX_PARTICLES_LITE if fx.lite() else MAX_PARTICLES

    def _add(self, kind: str, x: float, y: float, vx: float, vy: float, life: float, size: float,
             color: tuple = (255, 255, 255), gravity: float = 0.0, anchored: bool = False) -> None:
        if len(self.parts) >= self.cap:
            return
        self.parts.append(Particle(kind, x, y, vx, vy, life, life, size, color, gravity, anchored,
                                   self.rng.uniform(0, math.tau)))

    def _drops(self, x: float, y: float, n: int, power: float, color: tuple = DROP, anchored: bool = False,
               spread: float = 0.9) -> None:
        """A fountain of droplets thrown up and out, which fall back under gravity."""
        for _ in range(n):
            angle = -math.pi / 2 + self.rng.uniform(-spread, spread)
            speed = power * self.rng.uniform(0.45, 1.0)
            self._add("drop", x, y, math.cos(angle) * speed, math.sin(angle) * speed, self.rng.uniform(0.6, 1.1),
                      self.rng.uniform(1.8, 3.8), color, gravity=900.0, anchored=anchored)

    def jump(self, x: float, y: float) -> None:
        """Dust puffs where the feet left the platform."""
        for _ in range(4):
            self._add("puff", x + self.rng.uniform(-14, 14), y, self.rng.uniform(-50, 50), self.rng.uniform(-6, -26),
                      self.rng.uniform(0.25, 0.4), self.rng.uniform(4, 7), (230, 215, 190))

    def land(self, x: float, y: float, speed: float) -> None:
        """A harder landing kicks up more."""
        for side in (-1, 1):
            for _ in range(1 + int(min(speed, 13) / 5)):
                self._add("puff", x + side * self.rng.uniform(8, 22), y, side * self.rng.uniform(30, 90),
                          self.rng.uniform(-4, -18), self.rng.uniform(0.25, 0.45), self.rng.uniform(3, 6),
                          (225, 210, 185))

    def pickup(self, x: float, y: float, kind: str) -> None:
        """A ring and sparks in the pickup's colour."""
        color = {"rocket": (255, 110, 60), "shield": (80, 220, 255), "sabotage": (200, 90, 230)}.get(kind, DROP)
        self._add("ring", x, y, 0, 0, 0.45, 12, color)
        for _ in range(10):
            angle = self.rng.uniform(0, math.tau)
            speed = self.rng.uniform(60, 190)
            self._add("spark", x, y, math.cos(angle) * speed, math.sin(angle) * speed, self.rng.uniform(0.35, 0.6),
                      self.rng.uniform(2, 3.5), color)
        if kind == "rocket":
            self.rocket = 0.7

    def sabotage_sent(self, x: float, y: float) -> None:
        for _ in range(8):
            angle = self.rng.uniform(0, math.tau)
            self._add("spark", x, y, math.cos(angle) * 140, math.sin(angle) * 140, 0.5, 3, (200, 90, 230))

    def attacked(self, kind: str, x: float, y: float, surface_y: Optional[float]) -> None:
        """Somebody sabotaged us: grease drips off the potato, a surge sends a wave through the oil."""
        if kind == "grease":
            for _ in range(8):
                self._add("drop", x + self.rng.uniform(-18, 18), y - self.rng.uniform(0, 36), self.rng.uniform(-30, 30),
                          self.rng.uniform(-60, 0), self.rng.uniform(0.6, 1.0), self.rng.uniform(2.5, 4),
                          (255, 224, 90), gravity=500.0)
        elif kind == "surge":
            self.ripple = 1.0
            self.flash = max(self.flash, 0.6)
            if surface_y is not None:
                self.splash(x, surface_y, 1.0)

    def shield_saved(self, x: float, surface_y: float) -> None:
        """The shield popped and threw us out of the oil."""
        self.flash = max(self.flash, 0.5)
        self.splash(x, surface_y, 1.2)
        self._add("ring", x, surface_y - 20, 0, 0, 0.5, 20, (80, 220, 255))

    def death(self, x: float, surface_y: float) -> None:
        """The potato goes in: a big splash, then it sizzles."""
        self.flash = max(self.flash, 0.8)
        self.ripple = 1.0
        self.splash(x, surface_y, 1.6)
        for _ in range(10):
            self._add("steam", x + self.rng.uniform(-30, 30), surface_y - self.rng.uniform(0, 20),
                      self.rng.uniform(-14, 14), self.rng.uniform(-60, -110), self.rng.uniform(0.9, 1.5),
                      self.rng.uniform(9, 16), STEAM)

    def splash(self, x: float, surface_y: float, power: float = 1.0) -> None:
        self._drops(x, surface_y, int(14 * power) + 4, 340 * power, spread=1.0)
        self._add("ring", x, surface_y, 0, 0, 0.5, 18 * power, OIL_SHINE)

    # ------------------------------------------------------------------
    # Update
    # ------------------------------------------------------------------
    def update(self, dt: float, *, surface_y: Optional[float], left: float, right: float, h: float,
               player: Optional[tuple[float, float]] = None, rocketing: bool = False) -> None:
        """Advance everything by ``dt`` seconds.

        ``surface_y``: where the oil surface is on screen (``None`` = not shown: the height of the oil
        of the potato being watched is unknown), ``player``: the potato's feet on screen while it is climbing, ``rocketing``: a rocket is carrying it.
        """
        dt = min(dt, 0.1)
        self.t += dt
        self.ripple = max(0.0, self.ripple - dt * 0.7)
        self.flash = max(0.0, self.flash - dt * 1.6)
        self.rocket = max(0.0, self.rocket - dt)

        target = 0.0
        if surface_y is not None and player is not None:
            gap = surface_y - player[1]                     # how far the feet are above the oil
            target = fx.clamp01(1.0 - (gap - 50.0) / 320.0)
        self.danger += (target - self.danger) * min(1.0, dt * 4)

        if surface_y is not None:
            self._ambient(dt, surface_y, left, right, h)
        if player is not None and (rocketing or self.rocket > 0):
            self._add("spark", player[0] + self.rng.uniform(-8, 8), player[1] + 6, self.rng.uniform(-25, 25),
                      self.rng.uniform(120, 220), self.rng.uniform(0.25, 0.45), self.rng.uniform(3, 6),
                      self.rng.choice(((255, 150, 50), (255, 210, 90), (255, 90, 40))))

        alive = []
        for p in self.parts:
            p.life -= dt
            if p.life <= 0:
                continue
            p.vy += p.gravity * dt
            p.x += p.vx * dt
            p.y += p.vy * dt
            if p.kind in ("bubble", "ember", "steam"):
                p.x += math.sin(self.t * 3 + p.phase) * (14 if p.kind == "bubble" else 22) * dt
            if p.anchored and surface_y is None:
                continue
            if p.kind == "bubble" and p.y <= 0:             # reached the surface: pop into two droplets
                if surface_y is not None:
                    self._drops(p.x, surface_y, 2, 120, anchored=False, spread=0.6)
                continue
            if p.kind == "drop" and p.gravity and surface_y is not None and p.vy > 0 \
                    and p.y >= (0.0 if p.anchored else surface_y) and p.life < p.max_life - 0.1:
                continue                                   # fell back into the oil
            if p.kind == "drop" and not p.anchored and p.y > h + 40:
                continue
            alive.append(p)
        self.parts = alive

    def _ambient(self, dt: float, surface_y: float, left: float, right: float, h: float) -> None:
        d = self.danger
        rates = {"bubble": 5.0 + 9.0 * d, "steam": 2.5 + 5.0 * d, "ember": 2.0 + 4.0 * d}
        if fx.lite():
            rates = {"bubble": rates["bubble"] * 0.5, "steam": 0.0, "ember": 0.0}
        for kind, rate in rates.items():
            self._acc[kind] += rate * dt
            while self._acc[kind] >= 1.0:
                self._acc[kind] -= 1.0
                x = self.rng.uniform(left + 14, right - 14)
                depth = min(self.rng.uniform(20, 170), max(24.0, h - surface_y - 4))
                if kind == "bubble":
                    self._add("bubble", x, depth, 0, -self.rng.uniform(35, 75), depth / 55 + 0.4,
                              self.rng.uniform(2.5, 6.5), BUBBLE, anchored=True)
                elif kind == "steam":
                    self._add("steam", x, -6, self.rng.uniform(-8, 8), -self.rng.uniform(25, 55),
                              self.rng.uniform(1.2, 2.2), self.rng.uniform(8, 16), STEAM, anchored=True)
                else:
                    self._add("ember", x, -4, 0, -self.rng.uniform(40, 90), self.rng.uniform(1.0, 2.0),
                              self.rng.uniform(1.5, 2.6), EMBER, anchored=True)
        self._boil -= dt   # now and then a patch of oil boils over in a burst of droplets
        if self._boil <= 0:
            self._boil = self.rng.uniform(1.2, 3.0) / (1.0 + 1.5 * d)
            self._drops(self.rng.uniform(left + 30, right - 30), -2, self.rng.randint(4, 8), 190, anchored=True)

    # ------------------------------------------------------------------
    # Drawing
    # ------------------------------------------------------------------
    def _layer_for(self, w: int, h: int) -> pygame.Surface:
        """One see-through canvas, kept between frames: everything translucent is drawn on it, then blitted once."""
        key = (w, h, gfx.scale())
        if self._layer is None or key != self._layer_key:
            self._layer, self._layer_key = gfx.surface((w, h), pygame.SRCALPHA), key
        self._layer.fill((0, 0, 0, 0))
        return self._layer

    def _wave(self, left: float, right: float, surface_y: float, amp: float, phase: float, freq: float,
              step: int = 20) -> list[tuple[float, float]]:
        boost = 1.0 + 2.2 * self.ripple
        return [(x, surface_y + math.sin(x * freq + phase) * amp * boost
                 + (math.sin(x * 0.012 - self.t * 3.0) * 14 * self.ripple))
                for x in range(int(left), int(right) + 1, step)] + [(right, surface_y)]

    def draw_oil(self, canvas: pygame.Surface, surface_y: float, left: float, right: float) -> None:
        """The oil itself: a gradient body, a darker back wave, the lit front wave and a shine on top."""
        h = canvas.get_height()
        if surface_y >= h:
            return
        lite = fx.lite()
        top = max(0.0, surface_y)
        gfx.rect(canvas, OIL_DEEP, (left, top, right - left, h - top))   # the deepest colour fills everything...
        if not lite:                                                       # ...and lighter strips sit on top of it
            for i in range(DEPTH_BANDS):
                y = surface_y + i * BAND_H
                if y > h:
                    break
                shade = fx.lerp_color(OIL_TOP, OIL_DEEP, fx.clamp01(i / (DEPTH_BANDS - 1)))
                gfx.rect(canvas, shade, (left, max(0.0, y), right - left, BAND_H + 1))
        ticks = self.t
        back = self._wave(left, right, surface_y - 3, 5.0, ticks * 2.4 + 1.3, 0.031)
        front = self._wave(left, right, surface_y, 6.0, ticks * 3.0, 0.04)
        gfx.polygon(canvas, (214, 118, 16), back + [(right, h), (left, h)])
        gfx.polygon(canvas, OIL_TOP, front + [(right, h), (left, h)])
        gfx.lines(canvas, OIL_SHINE, False, front[:-1], 4)
        if not lite:                                                       # glints sliding along the surface
            for i in range(4):
                x0 = left + ((ticks * 55 + i * (right - left) / 4) % (right - left))
                length = 26 + 10 * math.sin(ticks + i)
                y0 = surface_y + math.sin(x0 * 0.04 + ticks * 3.0) * 6 * (1.0 + 2.2 * self.ripple) - 2
                gfx.line(canvas, (255, 250, 215), (x0, y0), (min(right, x0 + length), y0), 2)

    def draw_particles(self, canvas: pygame.Surface, surface_y: Optional[float]) -> None:
        """Bubbles, droplets, sparks and puffs on the canvas; steam, embers and rings blended through one layer."""
        if not self.parts:
            return
        w, h = canvas.get_size()
        soft = [p for p in self.parts if p.kind in ("steam", "puff", "ring", "ember")]
        layer = self._layer_for(w, h) if soft and not fx.lite() else None
        for p in self.parts:
            sy = p.y + (surface_y if p.anchored and surface_y is not None else 0.0)
            if sy < -30 or sy > h + 30:
                continue
            age = p.age
            if p.kind == "bubble":
                r = max(1, int(p.size * (0.8 + 0.4 * age)))
                gfx.circle(canvas, p.color, (int(p.x), int(sy)), r, 1)
                gfx.circle(canvas, (255, 250, 225), (int(p.x - r * 0.35), int(sy - r * 0.35)), max(1, r // 3))
            elif p.kind in ("drop", "spark"):
                gfx.circle(canvas, p.color, (int(p.x), int(sy)), max(1, int(p.size * (1.0 - 0.5 * age))))
            elif layer is None:                                   # lite: opaque, and only the cheap ones
                if p.kind in ("puff", "ring"):
                    gfx.circle(canvas, p.color, (int(p.x), int(sy)), max(1, int(p.size * (1.0 - age))),
                               2 if p.kind == "ring" else 0)
            elif p.kind == "steam":
                a = int(95 * math.sin(math.pi * min(1.0, age * 1.1)) * (1.0 - age * 0.3))
                gfx.circle(layer, (*p.color, max(0, a)), (int(p.x), int(sy)), int(p.size * (0.7 + 1.1 * age)))
            elif p.kind == "puff":
                gfx.circle(layer, (*p.color, int(150 * (1.0 - age))), (int(p.x), int(sy)), int(p.size * (0.7 + age)))
            elif p.kind == "ring":
                gfx.circle(layer, (*p.color, int(230 * (1.0 - age))), (int(p.x), int(sy)),
                           int(p.size * (0.4 + 2.4 * age)) + 1, 3)
            elif p.kind == "ember":
                a = int(255 * math.sin(math.pi * min(1.0, age)))
                gfx.circle(layer, (*p.color, max(0, a // 3)), (int(p.x), int(sy)), int(p.size * 3))
                gfx.circle(layer, (*p.color, max(0, a)), (int(p.x), int(sy)), max(1, int(p.size)))
        if layer is not None:
            canvas.blit(layer, (0, 0))

    def draw_glow(self, canvas: pygame.Surface, surface_y: Optional[float], left: float, right: float) -> None:
        """A heat glow above the oil, red-orange edges that pulse when it is close, and a flash for big moments."""
        if fx.lite():
            if self.flash > 0.05:
                gfx.rect(canvas, (255, 170, 60), (left, 0, right - left, 6), border_radius=0)
            return
        w, h = canvas.get_size()
        strength = max(self.danger, 0.0)
        if strength < 0.02 and self.flash < 0.02:
            return
        layer = self._layer_for(w, h)
        if surface_y is not None and strength >= 0.02:
            for i in range(9):                                       # warm light climbing up from the surface
                a = int(70 * strength * (1.0 - i / 9) ** 2)
                if a > 0:
                    gfx.rect(layer, (255, 140, 30, a), (left, surface_y - (i + 1) * 26, right - left, 28))
            pulse = 0.65 + 0.35 * math.sin(self.t * (4 + 6 * strength))
            for i in range(5):                                       # pulsing red edges
                a = int(150 * strength * pulse * (1.0 - i / 5) ** 2)
                if a > 0:
                    gfx.rect(layer, (230, 40, 20, a), (0, 0, w, h), width=(i + 1) * 9)
        if self.flash > 0.02:
            gfx.rect(layer, (255, 190, 80, int(140 * self.flash)), (0, 0, w, h))
        canvas.blit(layer, (0, 0))

    def draw_walls(self, canvas: pygame.Surface, ox: float, width: float, cam_y: float, view_h: float) -> None:
        """The fryer's steel walls with rivets that scroll with the climb, and a dark rim shading."""
        h = canvas.get_height()
        for x in (ox - 12, ox + width):
            gfx.rect(canvas, (120, 125, 140), (x, 0, 12, h))
            gfx.rect(canvas, (160, 166, 182), (x + (9 if x > ox else 0), 0, 3, h))
            spacing = 90
            first = int(cam_y // spacing) - 1
            for k in range(first, first + int(view_h // spacing) + 4):
                y = view_h * 0.62 - (k * spacing - cam_y)
                if -10 <= y <= h + 10:
                    gfx.circle(canvas, (86, 90, 104), (int(x + 6), int(y)), 3)
                    gfx.circle(canvas, (190, 196, 210), (int(x + 5), int(y - 1)), 1)
