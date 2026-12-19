"""Visual effects and UI animations (everything here is purely cosmetic).

Cosmetic randomness uses its own ``random.Random`` so it can never disturb the
deterministic simulation in :mod:`game.sim`.
"""

from __future__ import annotations

import colorsys
import math
import random
import time
from collections.abc import Callable
from typing import Optional

import pygame

from game import fonts, gfx, settings, sim

_rng = random.Random()

PERSONAL_BEST = "pb"
WORLD_RECORD = "wr"


# --------------------------------------------------------------------------
# Easing
# --------------------------------------------------------------------------
def lite() -> bool:
    """The player chose the cheaper look (Settings > Effects > Low)."""
    return settings.get("effects") == "low"


def _merge(rects: list[pygame.Rect]) -> list[pygame.Rect]:
    """Join overlapping rectangles, so that no pixel is blended twice."""
    out: list[pygame.Rect] = []
    for rect in rects:
        rect = rect.copy()
        hit = rect.collidelist(out)
        while hit >= 0:
            rect.union_ip(out.pop(hit))
            hit = rect.collidelist(out)
        out.append(rect)
    return out


class Layer:
    """A screen-sized transparent overlay that is only cleared and blitted where something gets drawn.

    Blending is by far the slowest part of the effects (above all in the browser), so never do it for the
    whole screen when a few small areas will do.
    """

    def __init__(self) -> None:
        self.surface: Optional[pygame.Surface] = None
        self.areas: list[pygame.Rect] = []
        self._scale = 1.0

    def begin(self, screen: pygame.Surface, rects: list[pygame.Rect]) -> pygame.Surface:
        """Clear the areas about to be drawn. Everything drawn must lie inside ``rects``."""
        if self.surface is None or self.surface.get_size() != screen.get_size() or self._scale != gfx.scale():
            self._scale = gfx.scale()
            self.surface = gfx.surface(screen.get_size(), pygame.SRCALPHA)
        bounds = self.surface.get_rect()
        self.areas = [r for r in _merge([r.clip(bounds) for r in rects]) if r.w and r.h]
        for area in self.areas:
            self.surface.fill((0, 0, 0, 0), area)
        return self.surface

    def end(self, screen: pygame.Surface, offset: tuple[int, int] = (0, 0)) -> None:
        assert self.surface is not None
        for area in self.areas:
            screen.blit(self.surface, area.move(offset), area)


def square(x: float, y: float, half: float) -> pygame.Rect:
    side = int(half * 2) + 4
    return pygame.Rect(int(x - half) - 2, int(y - half) - 2, side, side)


def wash(screen: pygame.Surface, color, alpha: int) -> None:
    """Tint the whole screen: the same result as blitting a translucent sheet, at a fraction of the cost."""
    if alpha <= 0:
        return
    keep = 255 - min(255, alpha)
    screen.fill((keep, keep, keep), special_flags=pygame.BLEND_RGB_MULT)
    if any(color[:3]):
        screen.fill(tuple(c * min(255, alpha) // 255 for c in color[:3]), special_flags=pygame.BLEND_RGB_ADD)


def clamp01(t: float) -> float:
    return max(0.0, min(1.0, t))


def ease_out_cubic(t: float) -> float:
    t = clamp01(t)
    return 1 - (1 - t) ** 3


def ease_in_out(t: float) -> float:
    t = clamp01(t)
    return t * t * (3 - 2 * t)


def ease_out_back(t: float) -> float:
    t = clamp01(t)
    c1, c3 = 1.70158, 2.70158
    return 1 + c3 * (t - 1) ** 3 + c1 * (t - 1) ** 2


def lerp(a: float, b: float, t: float) -> float:
    return a + (b - a) * t


def lerp_color(a, b, t: float):
    return tuple(int(lerp(x, y, t)) for x, y in zip(a, b))


def rainbow(phase: float, s: float = 0.85, v: float = 1.0) -> tuple[int, int, int]:
    r, g, b = colorsys.hsv_to_rgb(phase % 1.0, s, v)
    return int(r * 255), int(g * 255), int(b * 255)


# --------------------------------------------------------------------------
# Small UI animation helpers
# --------------------------------------------------------------------------
class PopIn:
    """Quick fade + zoom-in applied to a finished frame (call before flipping)."""

    def __init__(self, duration: float = 0.18):
        self.duration = duration
        self.start = time.perf_counter()

    @property
    def done(self) -> bool:
        return time.perf_counter() - self.start >= self.duration

    def apply(self, screen: pygame.Surface) -> None:
        t = (time.perf_counter() - self.start) / self.duration
        if t >= 1.0 or lite():
            return
        e = ease_out_cubic(t)
        scale = 0.94 + 0.06 * e
        w, h = screen.get_size()
        frame = screen.copy()
        screen.fill((0, 0, 0))
        scaled = gfx.smoothscale(frame, (max(1, int(w * scale)), max(1, int(h * scale))))
        scaled.set_alpha(int(255 * e))
        screen.blit(scaled, scaled.get_rect(center=(w // 2, h // 2)))


class HoverAnim:
    """Smoothly animates a 0..1 hover amount per widget key."""

    def __init__(self, speed: float = 12.0):
        self.speed = speed
        self.values: dict[object, float] = {}

    def update(self, key: object, hovered: bool, dt: float) -> float:
        cur = self.values.get(key, 0.0)
        target = 1.0 if hovered else 0.0
        cur += (target - cur) * min(1.0, dt * self.speed)
        self.values[key] = cur
        return cur


def staggered_slide(index: int, elapsed: float, delay: float = 0.05, duration: float = 0.35) -> tuple[float, float]:
    """(offset_x, alpha 0..1) for the ``index``-th button sliding in from the left."""
    t = clamp01((elapsed - index * delay) / duration)
    e = ease_out_back(t) if t < 1 else 1.0
    return (-1.0 + e) * 80.0, clamp01(t * 1.6)


def draw_wave_title(screen: pygame.Surface, text: str, center: tuple[int, int], size: int,
                    color=(255, 255, 255), shadow=(20, 40, 70), t: float = 0.0, amplitude: float = 5.0) -> None:
    """Draw ``text`` with each letter bobbing on a sine wave."""
    font = fonts.font(size)
    glyphs = [(ch, font.render(ch, True, color), font.render(ch, True, shadow)) for ch in text]
    total_w = sum(g[1].get_width() for g in glyphs)
    x = center[0] - total_w // 2
    for i, (_ch, surf, shad) in enumerate(glyphs):
        y = center[1] + math.sin(t * 3.0 + i * 0.55) * amplitude
        screen.blit(shad, (x + 3, y - surf.get_height() // 2 + 3))
        screen.blit(surf, (x, y - surf.get_height() // 2))
        x += surf.get_width()


# --------------------------------------------------------------------------
# Animated menu background
# --------------------------------------------------------------------------
_sky_cache: dict[tuple[int, int], pygame.Surface] = gfx.scaled_cache({})


def _sky(width: int, height: int) -> pygame.Surface:
    key = (width, height)
    if key not in _sky_cache:
        surf = gfx.surface((width, height))
        top, bottom = (40, 150, 225), (150, 220, 248)
        for y in range(height):
            gfx.line(surf, lerp_color(top, bottom, y / height), (0, y), (width, y))
        _sky_cache[key] = surf
    return _sky_cache[key]


class AmbientBackground:
    """Calm backdrop for the main menu: parallax clouds, rolling hills, drifting potatoes and twinkles."""

    def __init__(self, potato: Optional[pygame.Surface], width: int = sim.WIDTH, height: int = sim.HEIGHT):
        self.w, self.h = width, height
        self.t = 0.0
        # (x, y, scale, speed, shade) - farther clouds are smaller, slower and bluer
        self.clouds = [[_rng.uniform(0, width), _rng.uniform(20, height * 0.45), s, sp, shade]
                       for s, sp, shade in ((0.6, 6, (214, 236, 250)), (0.9, 11, (232, 244, 254)),
                                            (1.3, 18, (246, 251, 255))) for _ in range(3)]
        self._potato = potato
        self._sprite_scale = -1.0
        self.sprite: Optional[pygame.Surface] = None
        # x, y, phase, speed, sway
        self.potatoes = [[_rng.uniform(0, width), _rng.uniform(0, height), _rng.uniform(0, 6.28),
                          _rng.uniform(14, 30), _rng.uniform(10, 28)] for _ in range(6)]
        self.sparkles = [[_rng.uniform(0, width), _rng.uniform(0, height * 0.6), _rng.uniform(0, 6.28)] for _ in range(22)]

    def update(self, dt: float) -> None:
        self.t += dt
        for c in self.clouds:
            c[0] -= c[3] * dt
            if c[0] < -170 * c[2]:
                c[0] = self.w + 60
                c[1] = _rng.uniform(20, self.h * 0.45)
        for p in self.potatoes:
            p[1] -= p[3] * dt
            if p[1] < -50:
                p[0], p[1] = _rng.uniform(0, self.w), self.h + 50

    def _hills(self, screen: pygame.Surface, base: float, amp: float, wavelength: float, speed: float, color) -> None:
        pts = [(0, self.h)]
        for x in range(0, self.w + 24, 24):
            pts.append((x, base + math.sin((x + self.t * speed) / wavelength) * amp))
        pts.append((self.w, self.h))
        gfx.polygon(screen, color, pts)

    def _make_sprite(self) -> None:
        """The small drifting potato, redone whenever the render scale changes so it stays sharp."""
        self._sprite_scale = gfx.scale()
        potato = self._potato
        if potato is not None:
            self.sprite = gfx.sharp(potato, (36, max(1, int(36 * potato.get_height() / potato.get_width()))))

    def draw(self, screen: pygame.Surface) -> None:
        if self._sprite_scale != gfx.scale():
            self._make_sprite()
        screen.blit(_sky(self.w, self.h), (0, 0))
        for x, y, phase in self.sparkles:
            glow = (math.sin(self.t * 1.6 + phase) + 1) / 2
            if glow > 0.55:
                r = 1 + int(glow * 2)
                gfx.circle(screen, (255, 255, 255), (int(x), int(y)), r)
        for cx, cy, scale, _, shade in self.clouds:
            for dx, dy, r in ((0, 0, 26), (24, -10, 32), (52, 0, 26), (26, 8, 28)):
                gfx.circle(screen, shade, (int(cx + dx * scale), int(cy + dy * scale)), int(r * scale))
        self._hills(screen, self.h * 0.84, 18, 90, 14, (96, 178, 120))
        self._hills(screen, self.h * 0.90, 14, 60, 26, (62, 150, 96))
        if self.sprite is not None:
            for x, y, phase, _, sway in self.potatoes:
                px = x + math.sin(self.t * 0.8 + phase) * sway
                img = self.sprite if lite() else gfx.rotate(self.sprite, math.sin(self.t + phase) * 25)
                screen.blit(img, img.get_rect(center=(int(px), int(y))))


# --------------------------------------------------------------------------
# Record celebration (replaces the physics tumble on a new best)
# --------------------------------------------------------------------------
class _Spark:
    __slots__ = ("x", "y", "vx", "vy", "color", "size", "life", "max_life", "spin", "angle", "kind", "gravity")

    def __init__(self, x, y, vx, vy, color, size, life, kind="confetti", gravity=420.0):
        self.x, self.y, self.vx, self.vy = x, y, vx, vy
        self.color, self.size = color, size
        self.life = self.max_life = life
        self.spin = _rng.uniform(-9, 9)
        self.angle = _rng.uniform(0, 6.28)
        self.kind = kind
        self.gravity = gravity


class RecordCelebration:
    """A short, flashy animation shown instead of the death physics on a record."""

    DURATION = 2.6

    def __init__(self, kind: str, center: tuple[float, float], potato: pygame.Surface,
                 label: str, sublabel: str = "",
                 on_burst: Optional[Callable[[], None]] = None):
        self.layer = Layer()
        self.kind = kind
        self.t = 0.0
        self.origin = center
        self.potato = potato
        self._hi_potato: Optional[pygame.Surface] = None
        self._hi_scale = -1.0
        self.label = label
        self.sublabel = sublabel
        self.on_burst = on_burst
        self.sparks: list[_Spark] = []
        self.rings: list[tuple[float, float, float]] = []  # start_time, x, y
        self.next_burst = 0.0
        self.bursts_done = 0
        self.max_bursts = 7 if kind == WORLD_RECORD else 4
        self._flash_sent = False
        self.finished = False
        self.width = sim.WIDTH  # playfield width; the app sets it to the real drawing width
        self.oy = 0             # vertical offset of the playfield inside the drawing surface

    # ---- colours ----
    def _theme(self, phase: float = 0.0):
        if self.kind == WORLD_RECORD:
            return rainbow(self.t * 0.8 + phase)
        return lerp_color((255, 200, 40), (255, 240, 150), 0.5 + 0.5 * math.sin(self.t * 6 + phase))

    # ---- simulation ----
    def _burst(self, x: float, y: float, count: int, fireworks: bool) -> None:
        for _ in range(count):
            ang = _rng.uniform(0, math.tau)
            speed = _rng.uniform(120, 460) if fireworks else _rng.uniform(80, 340)
            color = rainbow(_rng.random()) if (self.kind == WORLD_RECORD or _rng.random() < 0.35) else \
                _rng.choice(((255, 215, 0), (255, 245, 170), (255, 170, 30), (255, 255, 255)))
            self.sparks.append(_Spark(
                x, y, math.cos(ang) * speed, math.sin(ang) * speed - (120 if not fireworks else 0),
                color, _rng.uniform(4, 9), _rng.uniform(0.9, 1.8),
                kind="spark" if fireworks else "confetti", gravity=260.0 if fireworks else 420.0,
            ))
        if self.on_burst:
            self.on_burst()

    def update(self, dt: float) -> bool:
        """Advance the animation. Returns True once it has finished."""
        self.t += dt
        if self.t < 0.02 and not self._flash_sent:
            self._flash_sent = True
            self.rings.append((0.0, *self.origin))
            self._burst(self.origin[0], self.origin[1], 36, fireworks=False)
        if self.t >= 0.35 and self.bursts_done < self.max_bursts and self.t >= self.next_burst:
            self.bursts_done += 1
            self.next_burst = self.t + (0.2 if self.kind == WORLD_RECORD else 0.3)
            bx = _rng.uniform(120, self.width - 120)
            by = _rng.uniform(90, 330)
            self.rings.append((self.t, bx, by))
            self._burst(bx, by, 34 if self.kind == WORLD_RECORD else 24, fireworks=True)
        for s in self.sparks:
            s.life -= dt
            s.vy += s.gravity * dt
            s.x += s.vx * dt
            s.y += s.vy * dt
            s.angle += s.spin * dt
        self.sparks = [s for s in self.sparks if s.life > 0]
        if self.t >= self.DURATION:
            self.finished = True
        return self.finished

    # ---- drawing ----
    def potato_pose(self) -> tuple[float, float, float, int]:
        """(x, y, angle, alpha) of the celebrating potato."""
        ox, oy = self.origin
        if self.t < 0.3:
            return ox, oy, 0.0, 255
        t = self.t - 0.3
        rise = ease_out_cubic(t / 1.5)
        x = lerp(ox, self.width / 2, ease_in_out(t / 1.0))
        y = lerp(oy, sim.HEIGHT * 0.36, rise) + math.sin(t * 5) * 6
        angle = t * 540.0 * (1.0 - 0.6 * clamp01(t / 2.0))
        fade = clamp01((self.t - (self.DURATION - 0.5)) / 0.5)
        return x, y, angle, int(255 * (1 - fade))

    def _potato_image(self) -> pygame.Surface:
        """The potato at the current render scale (redone when the scale changes)."""
        if self._hi_potato is None or self._hi_scale != gfx.scale():
            self._hi_scale = gfx.scale()
            self._hi_potato = gfx.sharp(self.potato, self.potato.get_size())
        return self._hi_potato

    def draw_lite(self, screen: pygame.Surface) -> None:
        for s in self.sparks[::2]:
            gfx.circle(screen, s.color, (int(s.x), int(s.y + self.oy)), max(2, int(s.size / 2)))
        px, py, angle, alpha = self.potato_pose()
        if alpha > 60:
            img = gfx.rotate(self._potato_image(), angle)
            screen.blit(img, img.get_rect(center=(px, py + self.oy)))
        if self.t > 0.45:
            x, y = screen.get_width() // 2, self.oy + int(sim.HEIGHT * 0.62)
            for text, size, color, dy in ((self.label, 54, self._theme(0.0), 0), (self.sublabel, 28, (255, 255, 255), 52)):
                if text:
                    for c, off in (((20, 20, 40), 3), (color, 0)):
                        img = fonts.font(size).render(text, True, c)
                        screen.blit(img, img.get_rect(center=(x + off, y + dy + off)))

    def draw(self, screen: pygame.Surface) -> None:
        if lite():
            self.draw_lite(screen)
            return
        # Screen shake on impact.
        shake = int(10 * (1 - self.t / 0.4)) if self.t < 0.4 else 0
        sx = _rng.randint(-shake, shake) if shake else 0
        sy = _rng.randint(-shake, shake) if shake else 0

        # Darken the world a little so the effects pop.
        wash(screen, (10, 10, 30), int(130 * ease_out_cubic(self.t / 0.5)))

        areas = [square(rx, ry + self.oy, 30 + (self.t - start) * 520)
                 for start, rx, ry in self.rings if 0 <= self.t - start < 0.9]
        for s in self.sparks:
            half = s.size * 2 + (abs(s.vx) + abs(s.vy)) * 0.04
            areas.append(square(s.x, s.y + self.oy, half))
        overlay = self.layer.begin(screen, areas)

        # Rings / shockwaves.
        for start, rx, ry in self.rings:
            age = self.t - start
            if 0 <= age < 0.9:
                radius = int(30 + age * 520)
                alpha = int(220 * (1 - age / 0.9))
                col = (*self._theme(start), alpha)
                gfx.circle(overlay, col, (int(rx), int(ry + self.oy)), radius, max(2, int(8 * (1 - age / 0.9))))

        # Sparks and confetti.
        for s in self.sparks:
            a = int(255 * clamp01(s.life / s.max_life))
            if s.kind == "spark":
                tail = (s.x - s.vx * 0.04, s.y + self.oy - s.vy * 0.04)
                gfx.line(overlay, (*s.color, a), tail, (s.x, s.y + self.oy), max(2, int(s.size / 2)))
                gfx.circle(overlay, (*s.color, a), (int(s.x), int(s.y + self.oy)), max(2, int(s.size / 2)))
            else:
                size = s.size
                dx, dy = math.cos(s.angle) * size, math.sin(s.angle) * size
                ys = s.y + self.oy
                pts = [(s.x - dx, ys - dy * 0.4), (s.x + dx, ys + dy * 0.4),
                       (s.x + dx * 0.6, ys + dy * 0.4 + size * 0.5), (s.x - dx * 0.6, ys - dy * 0.4 + size * 0.5)]
                gfx.polygon(overlay, (*s.color, a), pts)

        self.layer.end(screen, (sx, sy))
        if self.t < 0.25:  # initial white flash
            wash(screen, (255, 255, 255), int(230 * (1 - self.t / 0.25)))

        # The potato itself.
        px, py, angle, alpha = self.potato_pose()
        if alpha > 0:
            pulse = 1.0 + 0.35 * ease_out_back((self.t - 0.3) / 0.6) + 0.06 * math.sin(self.t * 12)
            if self.t < 0.3:
                pulse = 1.0 + 0.25 * (self.t / 0.3)
            size = (int(self.potato.get_width() * pulse), int(self.potato.get_height() * pulse))
            img = gfx.rotate(gfx.sharp(self.potato, size), angle)
            img.set_alpha(alpha)
            # Glow behind the potato.
            side = int(max(img.get_width(), img.get_height()) * 2.4)
            glow = gfx.surface((side, side), pygame.SRCALPHA)
            glow_color = self._theme(0.3)
            for step in range(7):  # concentric translucent discs approximate a soft radial glow
                radius = int(side / 2 * (1 - step / 7))
                gfx.circle(glow, (*glow_color, 16), glow.get_rect().center, radius)
            glow.set_alpha(alpha)
            screen.blit(glow, glow.get_rect(center=(px + sx, py + self.oy + sy)))
            screen.blit(img, img.get_rect(center=(px + sx, py + self.oy + sy)))

        self._draw_banner(screen)

    def _draw_banner(self, screen: pygame.Surface) -> None:
        w, h = screen.get_size()
        appear = clamp01((self.t - 0.45) / 0.55)
        if appear <= 0:
            return
        scale = max(0.01, ease_out_back(appear))
        fade = clamp01((self.t - (self.DURATION - 0.4)) / 0.4)
        alpha = int(255 * clamp01(appear * 2) * (1 - fade))
        base = fonts.font(54)
        color = self._theme(0.0)
        pulse = 1.0 + 0.04 * math.sin(self.t * 9)
        text = base.render(self.label, True, color)
        shadow = base.render(self.label, True, (20, 20, 40))
        size = (max(1, int(text.get_width() * scale * pulse)), max(1, int(text.get_height() * scale * pulse)))
        text = gfx.smoothscale(text, size)
        shadow = gfx.smoothscale(shadow, size)
        text.set_alpha(alpha)
        shadow.set_alpha(alpha)
        cx, cy = w // 2, self.oy + int(sim.HEIGHT * 0.62)
        screen.blit(shadow, shadow.get_rect(center=(cx + 3, cy + 3)))
        screen.blit(text, text.get_rect(center=(cx, cy)))
        if self.sublabel:
            small = fonts.font(28).render(self.sublabel, True, (255, 255, 255))
            small.set_alpha(int(alpha * clamp01((self.t - 0.9) / 0.4)))
            screen.blit(small, small.get_rect(center=(cx, cy + 52)))


def pick_record_kind(points: int, personal_best: int, world_record: Optional[int]) -> Optional[str]:
    """Which celebration (if any) a finished run deserves."""
    if points < 5:
        return None
    if world_record is not None and points > world_record:
        return WORLD_RECORD
    if points > personal_best:
        return PERSONAL_BEST
    return None
