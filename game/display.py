"""The window, the canvas everything is drawn on, and the render scale.

Like before version 3, the game is drawn at the window's real resolution: one canvas pixel is
one screen pixel at scale 1, and a larger window simply shows more of the world instead of
stretching a small picture. The *render scale* setting zooms everything (1x, 1.5x, 2x, ... or
"fit window"): the canvas is ``window size / scale`` and is magnified when presented.

* The playfield is always ``sim.HEIGHT`` (600) logical pixels tall and starts at the left edge of
  the canvas; extra width shows more of the course ahead, extra height shows the out-of-bounds
  bands above and below it (so everyone plays the same field).
* The canvas is never smaller than 800x600 (the window is scaled down below that) and never larger
  than ``MAX_CANVAS`` (extra window space becomes bars) so lookahead stays reasonable.

Always use ``events()`` / ``mouse_pos()`` instead of ``pygame.event.get()`` /
``pygame.mouse.get_pos()`` so mouse positions are converted to canvas coordinates.
"""

from __future__ import annotations

from typing import NamedTuple, Optional

import pygame

from game import sim

BASE = (sim.WIDTH, sim.HEIGHT)
MAX_CANVAS = (1600, 1200)
BAR_COLOR = (12, 12, 22)
BAND_COLOR = (22, 38, 62)
BAND_EDGE = (110, 170, 220)


class Plan(NamedTuple):
    """How the canvas maps onto the window."""

    canvas_w: int
    canvas_h: int
    scale: float      # screen pixels per canvas pixel
    ox: int           # where the (scaled) canvas starts inside the window
    oy: int
    out_w: int
    out_h: int


def compute_plan(window_size: tuple[int, int], setting: float) -> Plan:
    """Pick the canvas size and the effective scale for a window and a scale setting."""
    ww, wh = max(1, window_size[0]), max(1, window_size[1])
    fit = min(ww / BASE[0], wh / BASE[1])
    if setting <= 0:  # fit: a fixed 800x600 canvas stretched to the window
        scale = fit
        cw, ch = BASE
    else:
        scale = min(setting, fit)  # never so big that the 800x600 minimum no longer fits
        cw = min(MAX_CANVAS[0], max(BASE[0], int(ww / scale + 1e-6)))
        ch = min(MAX_CANVAS[1], max(BASE[1], int(wh / scale + 1e-6)))
    out_w = min(ww, max(1, round(cw * scale)))
    out_h = min(wh, max(1, round(ch * scale)))
    return Plan(cw, ch, scale, (ww - out_w) // 2, (wh - out_h) // 2, out_w, out_h)


def to_canvas(pos: tuple[float, float], plan: Plan) -> tuple[int, int]:
    """Window position -> canvas position (may fall outside the canvas)."""
    return int((pos[0] - plan.ox) / plan.scale), int((pos[1] - plan.oy) / plan.scale)


def field_offset(canvas_h: int) -> int:
    """Vertical offset of the 600px playfield inside a canvas of height ``canvas_h``."""
    return max(0, (canvas_h - sim.HEIGHT) // 2)


_canvas: Optional[pygame.Surface] = None
_field: Optional[pygame.Surface] = None
_scaled: Optional[pygame.Surface] = None
_plan = compute_plan(BASE, 1.0)
_setting = 1.0
_version = 0
_windowed_size = BASE
_fullscreen = False


# ---------------------------------------------------------------------------
# Window / canvas management
# ---------------------------------------------------------------------------
def init(fullscreen: bool = False, scale: float = 1.0) -> pygame.Surface:
    """Create the (resizable) window and the canvas."""
    global _canvas, _fullscreen, _setting, _windowed_size
    _setting = scale
    _fullscreen = False
    _canvas = None
    _windowed_size = _window_size_for(scale)
    _open_window(False)
    _sync()
    if fullscreen:
        set_fullscreen(True)
    return canvas()


def _window_size_for(scale: float) -> tuple[int, int]:
    return (int(BASE[0] * scale), int(BASE[1] * scale)) if scale > 0 else BASE


def _open_window(fullscreen: bool) -> None:
    global _scaled
    _scaled = None
    if fullscreen:
        pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
    else:
        pygame.display.set_mode(_windowed_size, pygame.RESIZABLE)


def _sync() -> None:
    """Recompute the plan from the current window size; reallocate the canvas if its size changed."""
    global _canvas, _field, _plan, _scaled, _version
    window = pygame.display.get_surface()
    plan = compute_plan(window.get_size(), _setting)
    if _canvas is None or _canvas.get_size() != (plan.canvas_w, plan.canvas_h):
        _canvas = pygame.Surface((plan.canvas_w, plan.canvas_h)).convert()
        _canvas.fill(BAR_COLOR)
        _field = None
        _version += 1
    if (plan.out_w, plan.out_h) != (_plan.out_w, _plan.out_h):
        _scaled = None
    _plan = plan


def canvas() -> pygame.Surface:
    """The surface everything is drawn on. Re-fetch it every frame: it is replaced when the size changes."""
    if _canvas is None:
        return init(scale=_setting)
    return _canvas


def version() -> int:
    """Increases whenever the canvas is reallocated (cached backgrounds must be rebuilt)."""
    return _version


def scale_setting() -> float:
    return _setting


def set_scale(setting: float) -> None:
    """Change the render scale; a windowed game is resized to match (scale x 800x600)."""
    global _setting, _windowed_size
    if setting == _setting:
        return
    _setting = setting
    if not _fullscreen:
        _windowed_size = _window_size_for(setting)
        _open_window(False)
    _sync()


def is_fullscreen() -> bool:
    return _fullscreen


def set_fullscreen(enabled: bool) -> None:
    global _fullscreen, _windowed_size
    if enabled == _fullscreen:
        return
    if enabled:
        _windowed_size = pygame.display.get_surface().get_size()
    _fullscreen = enabled
    _open_window(enabled)
    _sync()


def toggle_fullscreen() -> bool:
    set_fullscreen(not _fullscreen)
    return _fullscreen


# ---------------------------------------------------------------------------
# Playfield helper: a 600px-tall strip drawn in sim coordinates, then placed into the canvas
# ---------------------------------------------------------------------------
def field_surface() -> pygame.Surface:
    """A (canvas width x 600) surface to draw the world on, in simulation coordinates."""
    global _field
    cv = canvas()
    if _field is None or _field.get_width() != cv.get_width():
        _field = pygame.Surface((cv.get_width(), sim.HEIGHT)).convert()
    return _field


def compose(field: pygame.Surface) -> pygame.Surface:
    """Put the playfield into the canvas, painting the out-of-bounds bands around it."""
    cv = canvas()
    oy = field_offset(cv.get_height())
    if oy:
        cv.fill(BAND_COLOR, (0, 0, cv.get_width(), oy))
        bottom = oy + sim.HEIGHT
        cv.fill(BAND_COLOR, (0, bottom, cv.get_width(), cv.get_height() - bottom))
    cv.blit(field, (0, oy))
    if oy:
        pygame.draw.line(cv, BAND_EDGE, (0, oy), (cv.get_width(), oy), 2)
        pygame.draw.line(cv, BAND_EDGE, (0, oy + sim.HEIGHT - 1), (cv.get_width(), oy + sim.HEIGHT - 1), 2)
    return cv


# ---------------------------------------------------------------------------
# Presenting and input
# ---------------------------------------------------------------------------
def present() -> None:
    """Show the canvas in the window (magnified by the render scale, centred, with bars)."""
    global _scaled
    _sync()
    window = pygame.display.get_surface()
    plan = _plan
    cv = canvas()
    if plan.ox or plan.oy:
        window.fill(BAR_COLOR)
    if (plan.out_w, plan.out_h) == cv.get_size():
        window.blit(cv, (plan.ox, plan.oy))
    else:
        if _scaled is None or _scaled.get_size() != (plan.out_w, plan.out_h):
            _scaled = pygame.Surface((plan.out_w, plan.out_h)).convert()
        pygame.transform.smoothscale(cv, (plan.out_w, plan.out_h), _scaled)
        window.blit(_scaled, (plan.ox, plan.oy))
    pygame.display.flip()


def mouse_pos() -> tuple[int, int]:
    return to_canvas(pygame.mouse.get_pos(), _plan)


def events() -> list[pygame.event.Event]:
    """``pygame.event.get()`` with mouse positions converted to canvas coordinates."""
    out = pygame.event.get()
    _sync()
    for event in out:
        if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION):
            event.pos = to_canvas(event.pos, _plan)
            if event.type == pygame.MOUSEMOTION:
                event.rel = (int(event.rel[0] / _plan.scale), int(event.rel[1] / _plan.scale))
    return out
