"""Sharp (full-resolution) drawing.

At a render scale other than 1 the canvas used to be drawn small and magnified when presented, which
blurred everything. Now the canvas holds the window's *real* pixels while all game code keeps working in
*logical* units (the 800x600-based coordinates the game was designed in):

* :class:`Hi` is a ``pygame.Surface`` whose pixels are physical but whose ``get_size()``, ``get_rect()``,
  ``blit()`` and ``fill()`` speak logical units. The canvas, text and offscreen layers made while sharp
  rendering is on are all ``Hi`` surfaces, so blitting one onto another is a plain 1:1 pixel copy.
* ``pygame.draw`` calls go through :func:`rect`, :func:`circle`, :func:`line`, ... which multiply the
  coordinates for a ``Hi`` target and are exactly ``pygame.draw`` for an ordinary ``Surface``.
* ``fonts.font()`` returns a font that renders at the physical size (see ``game/fonts.py``).
* An ordinary ``Surface`` (a cached sprite, say) blitted onto a ``Hi`` is enlarged on the fly: it works,
  it just is not any sharper than before.

At scale 1 none of this is active: ``surface()`` returns a normal ``Surface`` and every function here
reduces to the plain pygame call, so the default look and speed are unchanged.

Never blit a ``Hi`` onto an ordinary ``Surface``: pygame would copy its physical pixels at the wrong size.
Make offscreen drawing targets with :func:`surface` instead.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, Optional

import pygame

_scale = 1.0
_EPS = 1e-3
BIG_AREA = 90_000  # enlarging a surface with more pixels than this uses the fast (non-smoothing) scaler


def scale() -> float:
    """Physical pixels per logical pixel of the canvas in use (1.0 when sharp rendering is off)."""
    return _scale


def active() -> bool:
    return abs(_scale - 1.0) > _EPS


_listeners: list[Callable[[], None]] = []


def on_scale_change(callback: Callable[[], None]) -> None:
    """Call ``callback`` whenever the render scale changes (to drop things cached at the old scale)."""
    _listeners.append(callback)


def scaled_cache(cache: dict) -> dict:
    """Register a dict of cached surfaces that must be emptied when the render scale changes."""
    on_scale_change(cache.clear)
    return cache


def set_scale(value: float) -> None:
    global _scale
    value = float(value) if abs(value - 1.0) > _EPS else 1.0
    if value == _scale:
        return
    _scale = value
    for callback in _listeners:
        callback()


# ---------------------------------------------------------------------------
# Coordinate helpers
# ---------------------------------------------------------------------------
def _rect(rect: Any, s: float) -> pygame.Rect:
    """Logical rect-like -> physical ``Rect``. Both edges are rounded, so neighbours never gain a gap."""
    x, y, w, h = (rect.x, rect.y, rect.w, rect.h) if isinstance(rect, pygame.Rect) else tuple(rect)[:4]
    left, top = round(x * s), round(y * s)
    right, bottom = round((x + w) * s), round((y + h) * s)
    return pygame.Rect(left, top, max(1, right - left) if w > 0 else 0, max(1, bottom - top) if h > 0 else 0)


def _point(p: Any, s: float) -> tuple[int, int]:
    return round(p[0] * s), round(p[1] * s)


def _width(width: int, s: float) -> int:
    return max(1, round(width * s)) if width > 0 else 0


def _lsize(psize: tuple[int, int], s: float) -> tuple[int, int]:
    return max(1, round(psize[0] / s)), max(1, round(psize[1] / s))


# ---------------------------------------------------------------------------
# The surface
# ---------------------------------------------------------------------------
class Hi(pygame.Surface):
    """Physical pixels, logical coordinates. See the module docstring."""

    scale: float
    lsize: tuple[int, int]

    def __init__(self, size: tuple[int, int], flags: int = 0, scale: Optional[float] = None, physical: bool = False):
        s = _scale if scale is None else float(scale)
        if physical:  # ``size`` already counts real pixels
            psize = (max(1, int(size[0])), max(1, int(size[1])))
            logical = _lsize(psize, s)
        else:
            logical = (max(1, int(size[0])), max(1, int(size[1])))
            psize = (max(1, round(logical[0] * s)), max(1, round(logical[1] * s)))
        super().__init__(psize, flags)
        self.scale = s
        self.lsize = logical

    # -- construction ------------------------------------------------------
    @classmethod
    def adopt(cls, pixels: pygame.Surface, scale: float, lsize: Optional[tuple[int, int]] = None) -> Hi:
        """Wrap already-rendered physical ``pixels`` (a copy: pygame cannot re-class a Surface)."""
        flags = pixels.get_flags() & pygame.SRCALPHA
        new = cls(pixels.get_size(), flags, scale, physical=True)
        if lsize is not None:
            new.lsize = (int(lsize[0]), int(lsize[1]))
        pygame.Surface.blit(new, pixels, (0, 0))
        alpha = pixels.get_alpha()
        if alpha is not None and alpha < 255:
            new.set_alpha(alpha)
        return new

    # -- size, in logical units -------------------------------------------
    def get_size(self) -> tuple[int, int]:
        return self.lsize

    def get_width(self) -> int:
        return self.lsize[0]

    def get_height(self) -> int:
        return self.lsize[1]

    def get_rect(self, **kwargs: Any) -> pygame.Rect:
        rect = pygame.Rect(0, 0, *self.lsize)
        for key, value in kwargs.items():
            setattr(rect, key, value)
        return rect

    def physical_size(self) -> tuple[int, int]:
        return pygame.Surface.get_size(self)

    # -- drawing, in logical units ----------------------------------------
    def copy(self) -> Hi:
        new = super().copy()
        new.scale, new.lsize = self.scale, self.lsize
        return new

    def fill(self, color: Any, rect: Any = None, special_flags: int = 0) -> pygame.Rect:
        if rect is not None:
            rect = _rect(rect, self.scale)
        return super().fill(color, rect, special_flags)

    def set_clip(self, rect: Any = None) -> None:
        super().set_clip(None if rect is None else _rect(rect, self.scale))

    def get_clip(self) -> pygame.Rect:
        clip = super().get_clip()
        s = self.scale
        return pygame.Rect(round(clip.x / s), round(clip.y / s), round(clip.w / s), round(clip.h / s))

    def blit(self, source: pygame.Surface, dest: Any = (0, 0), area: Any = None, special_flags: int = 0) -> pygame.Rect:
        s = self.scale
        x, y = dest[0], dest[1]
        if isinstance(source, Hi):
            if abs(source.scale - s) > _EPS:  # made at another scale (a stale cache): resize it once
                source = rescaled(source, s)
            return super().blit(source, _point((x, y), s), None if area is None else _rect(area, s), special_flags)
        if area is not None:
            clipped = pygame.Rect(area).clip(source.get_rect())
            if not clipped.w or not clipped.h:
                return pygame.Rect(0, 0, 0, 0)
            source = source.subsurface(clipped)
            x, y = x + clipped.x - pygame.Rect(area).x, y + clipped.y - pygame.Rect(area).y
        w, h = source.get_size()
        # Round both edges so a tiled picture keeps no seams.
        left, top = round(x * s), round(y * s)
        size = (max(1, round((x + w) * s) - left), max(1, round((y + h) * s) - top))
        return super().blit(_resize(source, size), (left, top), None, special_flags)


def _resize(source: pygame.Surface, size: tuple[int, int]) -> pygame.Surface:
    if source.get_size() == size:
        return source
    if size[0] * size[1] > BIG_AREA:
        return pygame.transform.scale(source, size)
    try:
        return pygame.transform.smoothscale(source, size)
    except ValueError:  # smoothscale only takes 24/32-bit surfaces
        return pygame.transform.scale(source, size)


def rescaled(source: Hi, s: float) -> Hi:
    """``source`` redone for scale ``s``."""
    psize = (max(1, round(source.lsize[0] * s)), max(1, round(source.lsize[1] * s)))
    return Hi.adopt(_resize(source, psize), s, source.lsize)


def surface(size: tuple[int, int], flags: int = 0) -> pygame.Surface:
    """An offscreen drawing target of logical ``size``: sharp while sharp rendering is on."""
    if active():
        return Hi(size, flags)
    return pygame.Surface(size, flags)


# ---------------------------------------------------------------------------
# pygame.draw, scaled for Hi targets
# ---------------------------------------------------------------------------
def rect(target: pygame.Surface, color: Any, rect: Any, width: int = 0, border_radius: int = 0, **radii: int) -> pygame.Rect:
    if not isinstance(target, Hi):
        return pygame.draw.rect(target, color, rect, width, border_radius, **radii)
    s = target.scale
    scaled = {k: (round(v * s) if v >= 0 else v) for k, v in radii.items()}
    return pygame.draw.rect(target, color, _rect(rect, s), _width(width, s), round(border_radius * s), **scaled)


def circle(target: pygame.Surface, color: Any, center: Any, radius: float, width: int = 0, **quadrants: bool) -> pygame.Rect:
    if not isinstance(target, Hi):
        return pygame.draw.circle(target, color, center, radius, width, **quadrants)
    s = target.scale
    r = max(1, round(radius * s)) if radius > 0 else 0
    return pygame.draw.circle(target, color, _point(center, s), r, min(_width(width, s), r), **quadrants)


def ellipse(target: pygame.Surface, color: Any, rect: Any, width: int = 0) -> pygame.Rect:
    if not isinstance(target, Hi):
        return pygame.draw.ellipse(target, color, rect, width)
    s = target.scale
    return pygame.draw.ellipse(target, color, _rect(rect, s), _width(width, s))


def line(target: pygame.Surface, color: Any, start_pos: Any, end_pos: Any, width: int = 1) -> pygame.Rect:
    if not isinstance(target, Hi):
        return pygame.draw.line(target, color, start_pos, end_pos, width)
    s = target.scale
    return pygame.draw.line(target, color, _point(start_pos, s), _point(end_pos, s), max(1, _width(width, s)))


def lines(target: pygame.Surface, color: Any, closed: bool, points: Any, width: int = 1) -> pygame.Rect:
    if not isinstance(target, Hi):
        return pygame.draw.lines(target, color, closed, points, width)
    s = target.scale
    return pygame.draw.lines(target, color, closed, [_point(p, s) for p in points], max(1, _width(width, s)))


def polygon(target: pygame.Surface, color: Any, points: Any, width: int = 0) -> pygame.Rect:
    if not isinstance(target, Hi):
        return pygame.draw.polygon(target, color, points, width)
    s = target.scale
    return pygame.draw.polygon(target, color, [_point(p, s) for p in points], _width(width, s))


def arc(target: pygame.Surface, color: Any, rect: Any, start_angle: float, stop_angle: float, width: int = 1) -> pygame.Rect:
    if not isinstance(target, Hi):
        return pygame.draw.arc(target, color, rect, start_angle, stop_angle, width)
    s = target.scale
    return pygame.draw.arc(target, color, _rect(rect, s), start_angle, stop_angle, max(1, _width(width, s)))


# ---------------------------------------------------------------------------
# pygame.transform, aware of Hi
# ---------------------------------------------------------------------------
def smoothscale(source: pygame.Surface, size: tuple[int, int]) -> pygame.Surface:
    """Resize to a *logical* ``size`` (a plain pygame call for an ordinary Surface)."""
    if not isinstance(source, Hi):
        return pygame.transform.smoothscale(source, size)
    s = source.scale
    psize = (max(1, round(size[0] * s)), max(1, round(size[1] * s)))
    return Hi.adopt(pygame.transform.smoothscale(source, psize), s, (max(1, int(size[0])), max(1, int(size[1]))))


def sharp(source: pygame.Surface, size: tuple[int, int]) -> pygame.Surface:
    """An ordinary picture at logical ``size``, resampled to real pixels while sharp rendering is on."""
    size = (max(1, int(size[0])), max(1, int(size[1])))
    if isinstance(source, Hi):
        return smoothscale(source, size)
    if not active():
        return pygame.transform.smoothscale(source, size)
    s = _scale
    return Hi.adopt(pygame.transform.smoothscale(source, (max(1, round(size[0] * s)), max(1, round(size[1] * s)))), s, size)


def rotate(source: pygame.Surface, angle: float) -> pygame.Surface:
    if not isinstance(source, Hi):
        return pygame.transform.rotate(source, angle)
    return Hi.adopt(pygame.transform.rotate(source, angle), source.scale)


def rotozoom(source: pygame.Surface, angle: float, factor: float) -> pygame.Surface:
    if not isinstance(source, Hi):
        return pygame.transform.rotozoom(source, angle, factor)
    return Hi.adopt(pygame.transform.rotozoom(source, angle, factor), source.scale)

