"""The window, the canvas everything is drawn on, and the render scale.

Like before version 3, the game is drawn at the window's real resolution: one canvas pixel is
one screen pixel at scale 1, and a larger window simply shows more of the world instead of
stretching a small picture. The *render scale* setting zooms everything (1x, 1.5x, 2x, ... or
"fit window"): the canvas is ``window size / scale`` *logical* pixels. Game code keeps drawing in those
logical pixels, but at any scale other than 1 the canvas is a ``gfx.Hi`` surface holding the window's real
pixels, so the result is sharp instead of a small picture magnified (see ``game/gfx.py``).

In the browser the page used to stretch a small canvas to fit the window. The *Sharp graphics* setting
(on by default) now sizes the window to the browser's real pixels (capped at ``WEB_MAX_PIXELS``, since
weak computers cannot fill much more than full HD) and draws sharply, like on the desktop.

* The playfield is always ``sim.HEIGHT`` (600) logical pixels tall and starts at the left edge of
  the canvas, vertically centred (``field_offset``); extra width shows more of the course ahead and
  extra height shows the world carrying on through the (tinted) out-of-bounds zones above and
  below it, so everyone plays the same field.
* The canvas is never smaller than 800x600 (the window is scaled down below that) and never larger
  than ``MAX_CANVAS``.

Always use ``events()`` / ``mouse_pos()`` instead of ``pygame.event.get()`` /
``pygame.mouse.get_pos()`` so mouse positions are converted to canvas coordinates.
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable
from typing import NamedTuple, Optional

import pygame

from game import fonts, gfx, sim
from shared import web

BASE = (sim.WIDTH, sim.HEIGHT)
MAX_CANVAS = (3840, 2160)  # a 4K window at scale 1 still gets a full-size canvas
BAR_COLOR = (12, 12, 22)
WEB_MAX_PIXELS = 1920 * 1080  # a sharp browser window is drawn with at most this many pixels
WEB_SHARP_SETTING = 99.0      # "as large as fits": the scale is then just what fits the window (see compute_plan)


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
_scaled: Optional[pygame.Surface] = None
_plan = compute_plan(BASE, 1.0)
_setting = 1.0
_sharp = True  # browser only: size the window to the real pixels instead of letting the page stretch it
_version = 0
_windowed_size = BASE
_fullscreen = False


# ---------------------------------------------------------------------------
# Window / canvas management
# ---------------------------------------------------------------------------
def init(fullscreen: bool = False, scale: float = 1.0, sharp: bool = True) -> pygame.Surface:
    """Create the (resizable) window and the canvas."""
    global _canvas, _fullscreen, _setting, _sharp, _windowed_size
    _sharp = sharp
    if web.IS_WEB:
        fullscreen, scale = False, _web_setting()
    _setting = scale
    _fullscreen = False
    _canvas = None
    _windowed_size = _web_window() if web.IS_WEB else _window_size_for(scale)
    _open_window(False)
    _sync()
    if fullscreen:
        set_fullscreen(True)
    return canvas()


def web_window_size(browser: tuple[int, int]) -> tuple[int, int]:
    """A window with the browser's aspect ratio that is at least 800x600 (the page stretches it to fit)."""
    aspect = max(1, browser[0]) / max(1, browser[1])
    if aspect >= BASE[0] / BASE[1]:
        return min(2400, round(BASE[1] * aspect)), BASE[1]
    return BASE[0], min(2400, round(BASE[0] / aspect))


def web_pixel_size(browser: tuple[int, int], ratio: float) -> tuple[int, int]:
    """The browser window in real device pixels, shrunk to at most ``WEB_MAX_PIXELS`` (the page stretches the rest)."""
    w, h = max(1, browser[0]) * max(0.5, ratio), max(1, browser[1]) * max(0.5, ratio)
    if w * h > WEB_MAX_PIXELS:
        k = math.sqrt(WEB_MAX_PIXELS / (w * h))
        w, h = w * k, h * k
    return max(1, round(w)), max(1, round(h))


def _web_setting() -> float:
    return WEB_SHARP_SETTING if _sharp else 1.0


def _web_window() -> tuple[int, int]:
    if _sharp:
        return web_pixel_size(web.window_size(), web.pixel_ratio())
    return web_window_size(web.window_size())


def set_sharp(enabled: bool) -> None:
    """Browser only: switch between sharp full-resolution drawing and the small stretched canvas."""
    global _sharp, _setting, _windowed_size
    if not web.IS_WEB or enabled == _sharp:
        return
    _sharp = enabled
    _setting = _web_setting()
    _windowed_size = _web_window()
    _open_window(False)
    _sync()


def _window_size_for(scale: float) -> tuple[int, int]:
    return (int(BASE[0] * scale), int(BASE[1] * scale)) if scale > 0 else BASE


def _open_window(fullscreen: bool) -> None:
    global _scaled
    _scaled = None
    if fullscreen:
        pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
    else:
        # RESIZABLE in a browser would make SDL use the full screen resolution: far too many pixels
        pygame.display.set_mode(_windowed_size, 0 if web.IS_WEB else pygame.RESIZABLE)


def _sync() -> None:
    """Recompute the plan from the current window size; reallocate the canvas if its size changed."""
    global _canvas, _plan, _scaled, _version
    window = pygame.display.get_surface()
    plan = compute_plan(window.get_size(), _setting)
    sharp = abs(plan.scale - 1.0) > 1e-3  # any other scale: draw with the window's real pixels (see gfx)
    gfx.set_scale(plan.scale if sharp else 1.0)
    if (_canvas is None or _canvas.get_size() != (plan.canvas_w, plan.canvas_h)
            or isinstance(_canvas, gfx.Hi) != sharp or (sharp and _canvas.scale != gfx.scale())):
        if sharp:
            _canvas = gfx.Hi((plan.out_w, plan.out_h), 0, plan.scale, physical=True)
            _canvas.lsize = (plan.canvas_w, plan.canvas_h)
        else:
            _canvas = pygame.Surface((plan.canvas_w, plan.canvas_h)).convert()
        _canvas.fill(BAR_COLOR)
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
    if web.IS_WEB or setting == _setting:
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
    if web.IS_WEB or enabled == _fullscreen:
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
# Presenting and input
# ---------------------------------------------------------------------------
def present() -> None:
    """Show the canvas in the window (magnified by the render scale, centred, with bars)."""
    global _scaled, _mark_events, _mark_present_end
    start = time.perf_counter() if show_fps else 0.0
    if show_fps and _mark_events:
        _work.append(start - _mark_events)
    _mark_events = 0.0
    _sync()
    window = pygame.display.get_surface()
    plan = _plan
    cv = canvas()
    if (plan.out_w, plan.out_h) != window.get_size():  # bars (or a rounding sliver) around the canvas
        window.fill(BAR_COLOR)
    if isinstance(cv, gfx.Hi) or (plan.out_w, plan.out_h) == cv.get_size():
        window.blit(cv, (plan.ox, plan.oy))  # a sharp canvas already holds the window's pixels
    else:
        if _scaled is None or _scaled.get_size() != (plan.out_w, plan.out_h):
            _scaled = pygame.Surface((plan.out_w, plan.out_h)).convert()
        pygame.transform.smoothscale(cv, (plan.out_w, plan.out_h), _scaled)
        window.blit(_scaled, (plan.ox, plan.oy))
    if show_fps:
        _draw_fps(window)  # on the window itself: the canvas was already copied out, and most screens redraw it
    pygame.display.flip()
    if show_fps:
        _flip.append(time.perf_counter() - start)
    if web.IS_WEB:
        web.end_frame()
    if web.IS_WEB:
        _web_frame()
    if on_frame:
        on_frame()
    if show_fps:
        _mark_present_end = time.perf_counter()


FPS = 0 if web.IS_WEB else 60  # 0 = no limit: the browser paces frames itself
_frames = 0
on_frame: Optional[Callable[[], None]] = None  # background chores (cloud save)


def _web_frame() -> None:
    """Twice a second or so: follow rotation and resizing."""
    global _frames, _windowed_size
    _frames += 1
    if _frames % 30:
        return
    size = _web_window()
    if size != _windowed_size:
        _windowed_size = size
        _open_window(False)


show_fps = False  # set from the settings
_times: deque[float] = deque(maxlen=40)
_fps_label: Optional[pygame.Surface] = None
# Where a frame's time goes, shown next to the FPS in the browser (to find out why a machine is slow):
#   wait  = end of the last present() -> the next events() call (the browser drawing and delivering input)
#   work  = events() -> present() (the game's own update and drawing)
#   flip  = present() itself (copying the canvas to the window)
_wait: deque[float] = deque(maxlen=40)
_work: deque[float] = deque(maxlen=40)
_flip: deque[float] = deque(maxlen=40)
_mark_present_end = 0.0
_mark_events = 0.0


def _phase_text() -> str:
    if not (_wait and _work and _flip):
        return ""
    avg = lambda d: sum(d) / len(d) * 1000  # noqa: E731
    return f"  wait {avg(_wait):.0f}  work {avg(_work):.0f} (max {max(_work) * 1000:.0f})  flip {avg(_flip):.0f} ms"


def _draw_fps(target: pygame.Surface) -> None:
    """Frame rate in the bottom-left corner of `target` (the window), averaged over the last frames."""
    global _fps_label
    now = time.perf_counter()
    if _times and now - _times[-1] > 1.0:  # just came back from a pause or a dialog
        _times.clear()
    _times.append(now)
    if len(_times) < 2:
        return
    if _fps_label is None or len(_times) % 10 == 0 or int(now * 4) != int(_times[-2] * 4):
        rate = (len(_times) - 1) / (now - _times[0])
        extra = _phase_text() if web.IS_WEB else ""
        _fps_label = fonts.font(16).render(f"{rate:.0f} FPS{extra}", True, (255, 255, 255), (20, 20, 35))
    target.blit(_fps_label, (6, target.get_height() - _fps_label.get_height() - 6))


def mouse_pos() -> tuple[int, int]:
    return to_canvas(pygame.mouse.get_pos(), _plan)


DRAG_THRESHOLD = 14    # canvas pixels before a touch counts as a drag instead of a tap
_press: Optional[pygame.event.Event] = None
_drag_y: Optional[int] = None


def _touch_scroll(incoming: list[pygame.event.Event]) -> list[pygame.event.Event]:
    """Browser lists: a vertical drag becomes ``MOUSEWHEEL``; a tap is delivered when the finger lifts."""
    global _press, _drag_y
    out: list[pygame.event.Event] = []
    for event in incoming:
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            _press, _drag_y = event, None
            continue
        if event.type == pygame.MOUSEMOTION and _press is not None:
            dx, dy = event.pos[0] - _press.pos[0], event.pos[1] - _press.pos[1]
            if _drag_y is not None:
                out.append(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=(event.pos[1] - _drag_y) / 88))
                _drag_y = event.pos[1]
                continue
            if abs(dy) > DRAG_THRESHOLD and abs(dy) >= abs(dx):
                _drag_y = event.pos[1]
                continue
            if abs(dx) > DRAG_THRESHOLD:   # sideways: a slider, hand it over as a normal press
                out.append(_press)
                _press = None
        if event.type == pygame.MOUSEBUTTONUP and event.button == 1 and _press is not None:
            if _drag_y is None:
                out.append(_press)
            _press = None
            if _drag_y is not None:
                continue
        out.append(event)
    return out


def finger_pos(event: pygame.event.Event) -> tuple[int, int]:
    """A ``FINGER*`` event (0..1 across the window) in canvas coordinates."""
    w, h = pygame.display.get_surface().get_size()
    return to_canvas((event.x * w, event.y * h), _plan)


def events(scroll: bool = False) -> list[pygame.event.Event]:
    """``pygame.event.get()`` with mouse positions converted to canvas coordinates.

    ``scroll=True`` (scrollable screens) lets a finger drag scroll in the browser.
    """
    global _mark_events
    out = pygame.event.get()
    if show_fps and not _mark_events:
        _mark_events = time.perf_counter()
        if _mark_present_end:
            _wait.append(_mark_events - _mark_present_end)
    _sync()
    for event in out:
        if event.type in (pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP, pygame.MOUSEMOTION):
            event.pos = to_canvas(event.pos, _plan)
            if event.type == pygame.MOUSEMOTION:
                event.rel = (int(event.rel[0] / _plan.scale), int(event.rel[1] / _plan.scale))
    return _touch_scroll(out) if scroll and web.IS_WEB else out
