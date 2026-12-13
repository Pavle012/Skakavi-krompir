"""Powerup visuals: animated pickups, collect bursts, the shield bubble and
speed / slow-motion effects. Purely cosmetic (never affects the simulation)."""

from __future__ import annotations

import math
import random
from collections import deque
from typing import Any, Optional

import pygame

from game import fonts, fx, sim
from shared import web

_rng = random.Random()

ICON_SIZE = 30
SHIELD_RADIUS = 47
WARN_SECONDS = 2.0  # effects blink this long before they end

Color = tuple[int, int, int]


def _rgb(c) -> Color:
    return int(c[0]), int(c[1]), int(c[2])


def effect_kind(effect_type: Optional[str], value: float = 1.0, pid: str = "") -> str:
    """Visual category: coin / shield / boost / slow / orb."""
    if effect_type == "score":
        return "coin"
    if effect_type == "invincibility":
        return "shield"
    if effect_type == "speed":
        return "boost" if value > 1 else "slow"
    return "orb"


# ---------------------------------------------------------------------------
# Icons (drawn once with primitives, cached)
# ---------------------------------------------------------------------------
_icons: dict[tuple, pygame.Surface] = {}


def _star_points(cx: float, cy: float, outer: float, inner: float, points: int = 5, rot: float = -math.pi / 2):
    pts = []
    for i in range(points * 2):
        r = outer if i % 2 == 0 else inner
        a = rot + i * math.pi / points
        pts.append((cx + math.cos(a) * r, cy + math.sin(a) * r))
    return pts


def icon(kind: str, color: Color, size: int = ICON_SIZE, big: bool = False) -> pygame.Surface:
    """A small glyph for a powerup kind, on a transparent surface."""
    key = (kind, color, size, big)
    cached = _icons.get(key)
    if cached is not None:
        return cached
    s = size * 4  # draw large, then smoothscale down for anti-aliasing
    surf = pygame.Surface((s, s), pygame.SRCALPHA)
    c = s / 2
    light = fx.lerp_color(color, (255, 255, 255), 0.55)
    dark = fx.lerp_color(color, (0, 0, 0), 0.35)
    white = (255, 255, 255)
    if kind == "coin":
        pygame.draw.circle(surf, dark, (c, c), s * 0.46)
        pygame.draw.circle(surf, color, (c, c), s * 0.40)
        pygame.draw.circle(surf, light, (c, c), s * 0.40, width=int(s * 0.05))
        pygame.draw.polygon(surf, white, _star_points(c, c, s * (0.30 if big else 0.24), s * 0.12))
    elif kind == "shield":
        top, bottom = s * 0.14, s * 0.90
        pts = [(c, top), (s * 0.84, s * 0.26), (s * 0.80, s * 0.55), (c, bottom), (s * 0.20, s * 0.55), (s * 0.16, s * 0.26)]
        pygame.draw.polygon(surf, dark, pts)
        inner = [(c + (x - c) * 0.82, c + (y - c) * 0.82 + s * 0.02) for x, y in pts]
        pygame.draw.polygon(surf, color, inner)
        pygame.draw.polygon(surf, white, [(c, s * 0.26), (s * 0.66, s * 0.34), (s * 0.64, s * 0.52), (c, s * 0.70)], width=int(s * 0.05))
    elif kind == "boost":
        for dx in (-0.14, 0.16):
            pts = [(c + s * (dx - 0.12), s * 0.22), (c + s * (dx + 0.14), c), (c + s * (dx - 0.12), s * 0.78),
                   (c + s * (dx - 0.24), s * 0.78), (c + s * (dx + 0.02), c), (c + s * (dx - 0.24), s * 0.22)]
            pygame.draw.polygon(surf, white, pts)
    elif kind == "slow":
        pygame.draw.circle(surf, white, (c, c), s * 0.36, width=int(s * 0.07))
        pygame.draw.line(surf, white, (c, c), (c, s * 0.28), int(s * 0.07))
        pygame.draw.line(surf, white, (c, c), (s * 0.66, c + s * 0.08), int(s * 0.07))
        pygame.draw.circle(surf, white, (c, c), s * 0.05)
    else:
        pygame.draw.circle(surf, white, (c, c), s * 0.30, width=int(s * 0.07))
        pygame.draw.line(surf, white, (c, s * 0.34), (c, s * 0.66), int(s * 0.07))
        pygame.draw.line(surf, white, (s * 0.34, c), (s * 0.66, c), int(s * 0.07))
    out = pygame.transform.smoothscale(surf, (size, size))
    _icons[key] = out
    return out


_halos: dict[tuple, pygame.Surface] = {}


def _halo(color: Color, pulse: float) -> pygame.Surface:
    """Soft glow made of concentric translucent discs."""
    halo = _halos.get((color, pulse))
    if halo is None:
        side = 96
        halo = _halos[(color, pulse)] = pygame.Surface((side, side), pygame.SRCALPHA)
        for i in range(6):
            radius = int(side / 2 * (1 - i / 6.5) * (0.78 + 0.22 * pulse))
            pygame.draw.circle(halo, (*color, 14 + i * 3), (side // 2, side // 2), radius)
    return halo


# ---------------------------------------------------------------------------
# Animated pickup on the playfield
# ---------------------------------------------------------------------------
def draw_pickup(screen: pygame.Surface, x: float, y: float, type_data: dict[str, Any], t: float) -> None:
    """Draw a floating, glowing, sparkling pickup whose top-left is (x, y)."""
    color = _rgb(type_data.get("color", (255, 255, 255)))
    kind = effect_kind(type_data.get("effect"), float(type_data.get("value", 0)) if type_data.get("effect") else 1.0)
    phase = (x * 0.013) % math.tau
    cx = x + sim.PICKUP_SIZE / 2
    cy = y + sim.PICKUP_SIZE / 2 + math.sin(t * 3.2 + phase) * 3.5
    pulse = 0.5 + 0.5 * math.sin(t * 4.0 + phase)

    if fx.lite():
        disc = sim.PICKUP_SIZE // 2 + 1
        ring = fx.lerp_color(color, (255, 255, 255), 0.5 + 0.5 * pulse)
        pygame.draw.circle(screen, ring, (int(cx), int(cy)), disc + 5 + int(pulse * 3), 2)
        pygame.draw.circle(screen, color, (int(cx), int(cy)), disc)
        glyph = icon(kind, color, big=kind == "coin" and float(type_data.get("value", 0)) >= 10)
        screen.blit(glyph, glyph.get_rect(center=(cx, cy)))
        return

    halo = _halo(color, round(pulse * 15) / 15)
    screen.blit(halo, halo.get_rect(center=(cx, cy)))

    # rotating dashed ring + orbiting sparkles
    ring_r = 21 + pulse * 2
    for i in range(8):
        a = t * 1.6 + phase + i * math.tau / 8
        if i % 2 == 0:
            pygame.draw.circle(screen, fx.lerp_color(color, (255, 255, 255), 0.5),
                               (int(cx + math.cos(a) * ring_r), int(cy + math.sin(a) * ring_r)), 2)
    for i in range(3):
        a = -t * 2.6 + phase + i * math.tau / 3
        r = 26 + math.sin(t * 5 + i) * 3
        pygame.draw.circle(screen, (255, 255, 255), (int(cx + math.cos(a) * r), int(cy + math.sin(a) * r)), 2)

    disc = sim.PICKUP_SIZE // 2 + 1
    pygame.draw.circle(screen, fx.lerp_color(color, (0, 0, 0), 0.4), (int(cx), int(cy)), disc + 2)
    pygame.draw.circle(screen, color, (int(cx), int(cy)), disc)
    big = kind == "coin" and float(type_data.get("value", 0)) >= 10
    glyph = icon(kind, color, big=big)
    screen.blit(glyph, glyph.get_rect(center=(cx, cy)))


# ---------------------------------------------------------------------------
# Effect manager
# ---------------------------------------------------------------------------
class _Spark:
    __slots__ = ("x", "y", "vx", "vy", "life", "max_life", "color", "size", "gravity", "drag")

    def __init__(self, x, y, vx, vy, life, color, size, gravity=140.0, drag=1.8):
        self.x, self.y, self.vx, self.vy = x, y, vx, vy
        self.life = self.max_life = life
        self.color, self.size, self.gravity, self.drag = color, size, gravity, drag


class _Ring:
    __slots__ = ("x", "y", "age", "life", "r0", "r1", "color", "width")

    def __init__(self, x, y, life, r0, r1, color, width=4):
        self.x, self.y, self.age, self.life = x, y, 0.0, life
        self.r0, self.r1, self.color, self.width = r0, r1, color, width


class _IconPop:
    __slots__ = ("x", "y", "age", "life", "surf")

    def __init__(self, x, y, surf, life=0.45):
        self.x, self.y, self.age, self.life, self.surf = x, y, 0.0, life, surf


_sprites: dict[str, pygame.Surface] = {}
_vignettes: dict[tuple[Color, int, int], pygame.Surface] = {}


VIGNETTE_STEPS, VIGNETTE_STEP = 26, 6


def _edges(size: tuple[int, int]) -> list[pygame.Rect]:
    """The four strips covering everything the vignette draws."""
    w, h = size
    band = VIGNETTE_STEPS * VIGNETTE_STEP
    return [pygame.Rect(0, 0, w, band), pygame.Rect(0, h - band, w, band),
            pygame.Rect(0, band, band, h - 2 * band), pygame.Rect(w - band, band, band, h - 2 * band)]


def _vignette(color: Color, size: tuple[int, int]) -> pygame.Surface:
    """Edge-darkening overlay in ``color`` (built once per colour and size)."""
    key = (color, size[0], size[1])
    v = _vignettes.get(key)
    if v is None:
        w, h = size
        v = pygame.Surface(size, pygame.SRCALPHA)
        for i in range(VIGNETTE_STEPS):
            alpha = int(125 * (1 - i / VIGNETTE_STEPS) ** 2.2)
            inset = i * VIGNETTE_STEP
            pygame.draw.rect(v, (*color, alpha), (inset, inset, w - 2 * inset, h - 2 * inset), width=VIGNETTE_STEP)
        _vignettes[key] = v
    return v


class PowerupFX:
    """Owns all transient powerup visuals for one run."""

    TREND_COLORS = {"boost": (255, 70, 60), "slow": (80, 140, 255), "shield": (60, 220, 255)}

    def __init__(self) -> None:
        self.t = 0.0
        self.sparks: list[_Spark] = []
        self.rings: list[_Ring] = []
        self.pops: list[_IconPop] = []
        self.trail: deque[tuple[float, float]] = deque(maxlen=7)  # (y, angle) history per step
        self.lines: list[list[float]] = []   # speed lines: x, y, length, speed, alpha
        self.bubbles: list[list[float]] = []  # slow-mo bubbles: x, y, radius, drift, age
        self.levels = {"boost": 0.0, "slow": 0.0, "shield": 0.0}
        self.shield_age = 0.0
        self.flash: Optional[tuple[Color, float]] = None  # color, remaining
        self._ripple_timer = 0.0
        self.view_w = sim.WIDTH  # width of the drawing surface (updated by the draw calls)
        self.layer = fx.Layer()

    # ----- events -----
    def reset(self) -> None:
        self.__init__()  # type: ignore[misc]

    def on_step(self, run: sim.Run) -> None:
        self.trail.append((run.y, run.angle))

    def on_pickup(self, info: dict[str, Any]) -> None:
        color = _rgb(info.get("color", (255, 255, 255)))
        x, y = info["x"] + sim.PICKUP_SIZE / 2, info["y"] + sim.PICKUP_SIZE / 2
        kind = effect_kind(info.get("type"), float(info.get("value") or 0) if info.get("type") else 1.0)
        big = kind == "coin" and float(info.get("value") or 0) >= 10
        self.pops.append(_IconPop(x, y, icon(kind, color, 36, big)))
        self.rings.append(_Ring(x, y, 0.55, 10, 78 if big else 62, color, 5))
        self.rings.append(_Ring(x, y, 0.4, 6, 40, (255, 255, 255), 2))
        for _ in range(34 if big else 22):
            ang = _rng.uniform(0, math.tau)
            speed = _rng.uniform(90, 330 if big else 260)
            col = _rng.choice((color, fx.lerp_color(color, (255, 255, 255), 0.6), (255, 255, 255)))
            self.sparks.append(_Spark(x, y, math.cos(ang) * speed, math.sin(ang) * speed,
                                      _rng.uniform(0.45, 0.9), col, _rng.uniform(2, 4.5)))
        if kind == "shield":
            self.shield_age = 0.0
            self.flash = ((60, 220, 255), 0.35)
        elif kind == "boost":
            self.flash = ((255, 80, 60), 0.3)
        elif kind == "slow":
            self.flash = ((90, 140, 255), 0.4)
        elif big:
            self.flash = ((255, 210, 60), 0.2)

    def on_expire(self, info: dict[str, Any], center: tuple[float, float]) -> None:
        kind = effect_kind(info.get("type"), float(info.get("value") or 0))
        if kind == "shield":  # bubble pops into glassy shards
            x, y = center
            self.rings.append(_Ring(x, y, 0.45, SHIELD_RADIUS, SHIELD_RADIUS + 38, (140, 240, 255), 4))
            for i in range(18):
                ang = i * math.tau / 18 + _rng.uniform(-0.1, 0.1)
                speed = _rng.uniform(120, 260)
                self.sparks.append(_Spark(x + math.cos(ang) * SHIELD_RADIUS, y + math.sin(ang) * SHIELD_RADIUS,
                                          math.cos(ang) * speed, math.sin(ang) * speed, _rng.uniform(0.4, 0.8),
                                          (170, 245, 255), _rng.uniform(2.5, 5)))

    # ----- per-frame update -----
    def update(self, dt: float, run: sim.Run) -> None:
        self.t += dt
        for s in self.sparks:
            s.life -= dt
            damp = max(0.0, 1 - s.drag * dt)
            s.vx *= damp
            s.vy = s.vy * damp + s.gravity * dt
            s.x += s.vx * dt
            s.y += s.vy * dt
        self.sparks = [s for s in self.sparks if s.life > 0]
        for r in self.rings:
            r.age += dt
        self.rings = [r for r in self.rings if r.age < r.life]
        for p in self.pops:
            p.age += dt
        self.pops = [p for p in self.pops if p.age < p.life]
        if self.flash:
            color, left = self.flash
            left -= dt
            self.flash = (color, left) if left > 0 else None

        speed_eff = run.effects.get("speed")
        targets = {
            "boost": 1.0 if speed_eff and speed_eff["value"] > 1 else 0.0,
            "slow": 1.0 if speed_eff and speed_eff["value"] <= 1 else 0.0,
            "shield": 1.0 if "invincibility" in run.effects else 0.0,
        }
        for k, target in targets.items():
            self.levels[k] += (target - self.levels[k]) * min(1.0, dt * 6)
        if targets["shield"]:
            self.shield_age += dt

        # speed lines
        if targets["boost"] and not run.dead:
            while len(self.lines) < 16:
                self.lines.append([self.view_w + _rng.uniform(0, 200), _rng.uniform(0, sim.HEIGHT),
                                   _rng.uniform(70, 190), _rng.uniform(1100, 1900), _rng.uniform(70, 150)])
        for ln in self.lines:
            ln[0] -= ln[3] * dt
        self.lines = [ln for ln in self.lines if ln[0] + ln[2] > -10]

        # slow-motion bubbles + ripples
        if targets["slow"] and not run.dead:
            if len(self.bubbles) < 14 and _rng.random() < dt * 9:
                self.bubbles.append([_rng.uniform(0, self.view_w), sim.HEIGHT + 20, _rng.uniform(6, 20),
                                     _rng.uniform(18, 40), 0.0])
            self._ripple_timer += dt
            if self._ripple_timer > 0.9:
                self._ripple_timer = 0.0
                cx, cy = run.center
                self.rings.append(_Ring(cx, cy, 1.1, 30, 120, (130, 175, 255), 2))
        for b in self.bubbles:
            b[1] -= b[3] * dt
            b[4] += dt
        self.bubbles = [b for b in self.bubbles if b[1] > -30]

    # ----- drawing -----
    def draw_back(self, screen: pygame.Surface, run: sim.Run, oy: int = 0) -> None:
        """Speed lines and slow-motion bubbles (behind the potato). ``oy``: playfield offset in ``screen``."""
        self.view_w = screen.get_width()
        if not self.lines and not self.bubbles:
            return
        if fx.lite():
            for x, y, length, _speed, _alpha in self.lines[::2]:
                pygame.draw.line(screen, (255, 225, 215), (x, y + oy), (x + length, y + oy), 2)
            for x, y, r, _d, _age in self.bubbles[::2]:
                pygame.draw.circle(screen, (205, 230, 255), (int(x), int(y + oy)), int(r), 2)
            return
        areas = [pygame.Rect(int(x) - 3, int(y + oy) - 3, int(length) + 7, 10) for x, y, length, _s, _a in self.lines]
        areas += [fx.square(x, y + oy, r) for x, y, r, _d, _age in self.bubbles]
        ov = self.layer.begin(screen, areas)
        for x, y, length, _speed, alpha in self.lines:
            y += oy
            a = int(alpha * max(self.levels["boost"], 0.25))
            pygame.draw.line(ov, (255, 235, 225, a), (x, y), (x + length, y), 2)
            pygame.draw.line(ov, (255, 120, 90, a // 2), (x + length * 0.4, y + 3), (x + length, y + 3), 1)
        for x, y, r, _d, age in self.bubbles:
            y += oy
            a = int(185 * min(1.0, age * 2) * self.levels["slow"])
            pygame.draw.circle(ov, (200, 225, 255, a // 4), (int(x), int(y)), int(r))
            pygame.draw.circle(ov, (200, 225, 255, a), (int(x), int(y)), int(r), width=2)
            pygame.draw.circle(ov, (230, 240, 255, a), (int(x - r * 0.35), int(y - r * 0.35)), max(1, int(r * 0.18)))
        self.layer.end(screen)

    def draw_trail(self, screen: pygame.Surface, sprites, run: sim.Run, oy: int = 0) -> None:
        """Afterimages behind the potato while boosted."""
        level = self.levels["boost"]
        if level < 0.05 or run.dead:
            return
        hist = list(self.trail)
        for i, (y, angle) in enumerate(reversed(hist[:-1]), start=1):
            if fx.lite() and i not in (2, 4):
                continue
            alpha = int(150 * level * (1 - i / (len(hist) + 1)))
            if alpha <= 6:
                continue
            img = sprites.get(angle, max(10, alpha // 12 * 12))
            screen.blit(img, img.get_rect(center=(sim.PLAYER_X + sim.SPRITE_W / 2 - i * 17, y + sim.SPRITE_H / 2 + oy)))

    def draw_front(self, screen: pygame.Surface, run: sim.Run, center: tuple[float, float], oy: int = 0) -> None:
        """Shield bubble, slow-motion clock ring, rings, sparks and icon pops."""
        if fx.lite():
            self._draw_front_lite(screen, run, center, oy)
            return
        areas = []
        if self.levels["shield"] > 0.02 and not run.dead:
            areas.append(fx.square(*center, SHIELD_RADIUS * 1.75))  # glow plus the overshoot of the pop-in
        if self.levels["slow"] > 0.02 and not run.dead:
            areas.append(fx.square(*center, 46))
        for r in self.rings:
            areas.append(fx.square(r.x, r.y + oy, max(r.r0, r.r1) if r.age / r.life > 0.5 else
                                   fx.lerp(r.r0, r.r1, fx.ease_out_cubic(r.age / r.life))))
        for s in self.sparks:
            areas.append(fx.square(s.x, s.y + oy, s.size + (abs(s.vx) + abs(s.vy)) * 0.03))
        ov = self.layer.begin(screen, areas)
        if self.levels["shield"] > 0.02 and not run.dead:
            eff = run.effects.get("invincibility")
            remaining = (eff["end"] - run.sim_time) if eff else 0.0
            self._draw_shield(ov, center, remaining)
        if self.levels["slow"] > 0.02 and not run.dead:
            self._draw_clock_ring(ov, center)
        for r in self.rings:
            k = r.age / r.life
            radius = fx.lerp(r.r0, r.r1, fx.ease_out_cubic(k))
            width = max(1, int(r.width * (1 - k)))
            pygame.draw.circle(ov, (*r.color, int(230 * (1 - k))), (int(r.x), int(r.y + oy)), int(radius), width)
        for s in self.sparks:
            a = int(255 * fx.clamp01(s.life / s.max_life))
            sy = s.y + oy
            tail = (s.x - s.vx * 0.03, sy - s.vy * 0.03)
            pygame.draw.line(ov, (*s.color, a), tail, (s.x, sy), max(1, int(s.size * 0.6)))
            pygame.draw.circle(ov, (*s.color, a), (int(s.x), int(sy)), max(1, int(s.size / 2)))
        self.layer.end(screen)
        for p in self.pops:  # the collected icon zooms up and fades
            k = p.age / p.life
            scale = 1.0 + 1.8 * fx.ease_out_cubic(k)
            surf = pygame.transform.smoothscale(p.surf, (int(p.surf.get_width() * scale), int(p.surf.get_height() * scale)))
            surf.set_alpha(int(255 * (1 - k)))
            screen.blit(surf, surf.get_rect(center=(p.x, p.y + oy - 18 * k)))

    def _draw_front_lite(self, screen: pygame.Surface, run: sim.Run, center: tuple[float, float], oy: int) -> None:
        if not run.dead:
            effect = run.effects.get("invincibility")
            if effect and (effect["end"] - run.sim_time > WARN_SECONDS or int(self.t * 8) % 2):
                self._blit_sprite(screen, "shield", center)
            if self.levels["slow"] > 0.02:
                self._blit_sprite(screen, "slow", center)
        for r in self.rings:
            k = r.age / r.life
            radius = fx.lerp(r.r0, r.r1, fx.ease_out_cubic(k))
            pygame.draw.circle(screen, r.color, (int(r.x), int(r.y + oy)), int(radius), max(1, int(r.width * (1 - k))))
        for s in self.sparks[::2]:
            pygame.draw.circle(screen, s.color, (int(s.x), int(s.y + oy)), max(1, int(s.size * s.life / s.max_life)))
        for p in self.pops:
            screen.blit(p.surf, p.surf.get_rect(center=(p.x, p.y + oy - 40 * p.age / p.life)))

    def _blit_sprite(self, screen: pygame.Surface, kind: str, center: tuple[float, float]) -> None:
        """The shield bubble / clock ring drawn once, then reused as a still picture."""
        sprite = _sprites.get(kind)
        if sprite is None:
            sprite = _sprites[kind] = pygame.Surface((150, 150), pygame.SRCALPHA)
            painter = PowerupFX()
            painter.shield_age = 1.0
            painter.levels = {"boost": 0.0, "slow": 1.0, "shield": 1.0}
            if kind == "shield":
                painter._draw_shield(sprite, (75, 75), WARN_SECONDS * 2)
            else:
                painter._draw_clock_ring(sprite, (75, 75))
        screen.blit(sprite, sprite.get_rect(center=(int(center[0]), int(center[1]))))

    def _draw_shield(self, ov: pygame.Surface, center: tuple[float, float], remaining: float) -> None:
        cx, cy = center
        intro = fx.ease_out_back(self.shield_age / 0.4)
        radius = SHIELD_RADIUS * max(0.05, intro)
        level = self.levels["shield"]
        warn = 0.0
        if remaining < WARN_SECONDS:  # flicker faster as it runs out
            warn = 1.0
            level *= 0.55 + 0.45 * (0.5 + 0.5 * math.sin(self.t * (16 + 10 * (1 - remaining / WARN_SECONDS))))
        base = (70, 220, 255) if not warn else fx.lerp_color((70, 220, 255), (255, 170, 80), 0.5)
        hot = fx.lerp_color(base, (255, 255, 255), 0.6)
        ci = (int(cx), int(cy))

        for i in range(7):  # soft outer glow
            rr = int(radius * (1.4 - i * 0.06))
            pygame.draw.circle(ov, (*base, int((5 + i * 2) * level)), ci, rr)
        pygame.draw.circle(ov, (255, 255, 255, int(22 * level)), ci, int(radius))  # faint glassy body
        for i in range(9):  # edge glow: brighter towards the rim, like glass seen at a grazing angle
            rr = int(radius * (1 - i * 0.035))
            pygame.draw.circle(ov, (*base, int((95 - i * 10) * level)), ci, rr, 3)
        hl = pygame.Rect(0, 0, int(radius * 0.95), int(radius * 0.5))  # lit upper-left highlight
        hl.center = (int(cx - radius * 0.3), int(cy - radius * 0.52))
        pygame.draw.ellipse(ov, (255, 255, 255, int(80 * level)), hl)

        # rotating hexagon lattice (two layers, opposite directions)
        for scale, spin, alpha, width in ((0.9, 0.7, 190, 2), (0.58, -1.1, 130, 2)):
            pts = [(cx + math.cos(self.t * spin + i * math.tau / 6) * radius * scale,
                    cy + math.sin(self.t * spin + i * math.tau / 6) * radius * scale) for i in range(6)]
            pygame.draw.polygon(ov, (255, 255, 255, int(alpha * level)), pts, width)
            for px, py in pts:
                pygame.draw.circle(ov, (255, 255, 255, int(min(255, alpha * 1.3) * level)), (int(px), int(py)), 3)

        # rim: dark under-stroke for contrast on light skies, bright stroke on top, comet sweeping around it
        pygame.draw.circle(ov, (8, 60, 105, int(150 * level)), ci, int(radius) + 2, 6)
        pygame.draw.circle(ov, (*hot, int(235 * level)), ci, int(radius), 3)
        arc_rect = pygame.Rect(0, 0, int(radius * 2), int(radius * 2))
        arc_rect.center = ci
        sweep = -self.t * 3.2
        for i in range(6):
            start = sweep - i * 0.15
            pygame.draw.arc(ov, (255, 255, 255, int((255 - i * 40) * level)), arc_rect, start - 0.2, start, 5 - (i > 2) * 2)

        # orbiting sparks
        for i in range(5):
            a = self.t * 1.9 + i * math.tau / 5
            r = radius * (1.0 + 0.06 * math.sin(self.t * 5 + i))
            pygame.draw.circle(ov, (255, 255, 255, int(220 * level)), (int(cx + math.cos(a) * r), int(cy + math.sin(a) * r)), 2)

    def _draw_clock_ring(self, ov: pygame.Surface, center: tuple[float, float]) -> None:
        cx, cy = center
        level = self.levels["slow"]
        radius = 42
        pygame.draw.circle(ov, (20, 40, 110, int(90 * level)), (int(cx), int(cy)), radius + 1, 4)
        pygame.draw.circle(ov, (170, 205, 255, int(170 * level)), (int(cx), int(cy)), radius, 2)
        for i in range(12):  # tick marks turning slowly backwards
            a = -self.t * 0.5 + i * math.tau / 12
            long = i % 3 == 0
            r0, r1 = radius - (7 if long else 4), radius + 2
            pygame.draw.line(ov, (200, 220, 255, int((255 if long else 170) * level)),
                             (cx + math.cos(a) * r0, cy + math.sin(a) * r0), (cx + math.cos(a) * r1, cy + math.sin(a) * r1),
                             2 if long else 1)

    def _tint_in_browser(self) -> None:
        """The same vignettes and washes as below, as layers the browser composites over the game."""
        keys = ("boost", "slow", "shield")
        levels = [round(self.levels[k] * (0.45 if k == "shield" else 1.0), 2) for k in keys]
        fills: list = [None, None]
        if self.levels["slow"] > 0.02:
            fills[0] = [90, 130, 255, round(34 * self.levels["slow"] / 255, 3)]
        if self.flash:
            color, left = self.flash
            fills[1] = [*color, round(90 * min(1.0, left / 0.25) / 255, 2)]
        web.set_tint([self.TREND_COLORS[k] for k in keys], VIGNETTE_STEPS, VIGNETTE_STEP, levels, fills)

    def draw_tint(self, screen: pygame.Surface) -> None:
        """Screen-edge colour grading plus the pickup flash."""
        if fx.lite():  # a thin coloured frame instead of tinting the whole screen
            for key in ("boost", "slow", "shield"):
                if self.levels[key] > 0.5:
                    pygame.draw.rect(screen, self.TREND_COLORS[key], screen.get_rect(), 6)
            return
        if web.IS_WEB:
            self._tint_in_browser()
            return
        for key in ("boost", "slow", "shield"):
            level = self.levels[key]
            if level > 0.02:
                vig = _vignette(self.TREND_COLORS[key], screen.get_size())
                vig.set_alpha(int(255 * level * (0.45 if key == "shield" else 1.0)))
                for edge in _edges(screen.get_size()):
                    screen.blit(vig, edge, edge)
        if self.levels["slow"] > 0.02:
            fx.wash(screen, (90, 130, 255), int(34 * self.levels["slow"]))
        if self.flash:
            color, left = self.flash
            fx.wash(screen, color, int(90 * min(1.0, left / 0.25)))


# ---------------------------------------------------------------------------
# HUD for active effects
# ---------------------------------------------------------------------------
_hud_bg: Optional[pygame.Surface] = None


def draw_effect_hud(screen: pygame.Surface, run: sim.Run, t: float, label_for, oy: int = 0) -> None:  # label_for(kind) -> str
    """Icon + draining bar for each active effect (blinks when about to end)."""
    global _hud_bg
    if _hud_bg is None:
        _hud_bg = pygame.Surface((172, 30), pygame.SRCALPHA)
        pygame.draw.rect(_hud_bg, (0, 0, 0, 100), _hud_bg.get_rect(), border_radius=8)
    y = 40 + oy
    for name, eff in run.effects.items():
        color = fx.lerp_color(_rgb(eff.get("color", (255, 255, 255))), (255, 255, 255), 0.3)
        remaining = max(0.0, eff["end"] - run.sim_time)
        duration = max(0.001, eff.get("duration", remaining) or remaining)
        if remaining < WARN_SECONDS and int(t * 8) % 2 == 0:
            y += 34
            continue
        kind = effect_kind(name, eff["value"])
        screen.blit(_hud_bg, (8, y - 2))
        glyph = icon(kind, color, 24)
        screen.blit(glyph, (12, y))
        screen.blit(fonts.font(14).render(label_for(kind), True, (255, 255, 255)), (42, y - 1))
        bar = pygame.Rect(42, y + 15, 130, 6)
        pygame.draw.rect(screen, (30, 30, 40), bar, border_radius=3)
        pygame.draw.rect(screen, color, (bar.x, bar.y, int(bar.w * fx.clamp01(remaining / duration)), bar.h), border_radius=3)
        y += 34
