"""The window and the fixed 800x600 logical canvas.

The whole game draws on a logical canvas (``canvas()``). ``present()`` scales it to
the window with letterboxing, so any window size - or fullscreen - works with a
smooth, arbitrary scale factor (``pygame.SCALED`` only allows integer steps).
Mouse positions are translated back to canvas coordinates by ``events()`` and
``mouse_pos()``; always use those instead of ``pygame.event.get()`` /
``pygame.mouse.get_pos()``.
"""

from __future__ import annotations

from typing import Optional

import pygame

from game import sim

LOGICAL = (sim.WIDTH, sim.HEIGHT)
BAR_COLOR = (12, 12, 22)
MIN_WINDOW = (400, 300)

Layout = tuple[float, int, int, int, int]  # scale, offset_x, offset_y, width, height

_canvas: Optional[pygame.Surface] = None
_layout: Layout = (1.0, 0, 0, LOGICAL[0], LOGICAL[1])
_scaled: Optional[pygame.Surface] = None
_windowed_size = LOGICAL
_fullscreen = False


def compute_layout(window_size: tuple[int, int]) -> Layout:
    """Largest centred rectangle with the canvas' aspect ratio that fits the window."""
    ww, wh = max(1, window_size[0]), max(1, window_size[1])
    scale = min(ww / LOGICAL[0], wh / LOGICAL[1])
    w, h = max(1, int(LOGICAL[0] * scale)), max(1, int(LOGICAL[1] * scale))
    return scale, (ww - w) // 2, (wh - h) // 2, w, h


def to_logical(pos: tuple[float, float], layout: Layout) -> tuple[int, int]:
    """Convert a window position to canvas coordinates (may fall outside the canvas)."""
    scale, ox, oy, _w, _h = layout
    return int((pos[0] - ox) / scale), int((pos[1] - oy) / scale)


def init(fullscreen: bool = False) -> pygame.Surface:
    """Create the window (resizable) and the logical canvas."""
    global _canvas, _fullscreen
    _fullscreen = False
    _open_window(fullscreen=False)
    _canvas = pygame.Surface(LOGICAL).convert()
    if fullscreen:
        set_fullscreen(True)
    return _canvas


def _open_window(fullscreen: bool) -> None:
    global _scaled
    _scaled = None
    if fullscreen:
        pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
    else:
        pygame.display.set_mode(_windowed_size, pygame.RESIZABLE)


def canvas() -> pygame.Surface:
    """The surface everything is drawn on (always 800x600)."""
    if _canvas is None:
        return init()
    return _canvas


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


def toggle_fullscreen() -> bool:
    set_fullscreen(not _fullscreen)
    return _fullscreen


def present() -> None:
    """Scale the canvas into the window (letterboxed) and show it."""
    global _layout, _scaled
    window = pygame.display.get_surface()
    layout = compute_layout(window.get_size())
    scale, ox, oy, w, h = layout
    if layout != _layout:
        _layout = layout
        _scaled = None
    if ox or oy:
        window.fill(BAR_COLOR)
    if (w, h) == LOGICAL:
        window.blit(canvas(), (ox, oy))
    else:
        if _scaled is None or _scaled.get_size() != (w, h):
            _scaled = pygame.Surface((w, h)).convert()
        pygame.transform.smoothscale(canvas(), (w, h), _scaled)
        window.blit(_scaled, (ox, oy))
    pygame.display.flip()


def mouse_pos() -> tuple[int, int]:
    return to_logical(pygame.mouse.get_pos(), _layout)


def events() -> list[pygame.event.Event]:
    """``pygame.event.get()`` with mouse positions converted to canvas coordinates."""
    out = pygame.event.get()
    for event in out:
        if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION):
            event.pos = to_logical(event.pos, _layout)
            if event.type == pygame.MOUSEMOTION:
                scale = _layout[0]
                event.rel = (int(event.rel[0] / scale), int(event.rel[1] / scale))
    return out
