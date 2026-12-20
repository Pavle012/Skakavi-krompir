"""A small "please wait" screen for slow, blocking server calls (sign-in, cloud save download, ...).

:func:`run` calls a blocking function in a background thread while the main thread keeps drawing a
spinner and handling the window, so the game never looks frozen.  Quick calls (under ``SHOW_AFTER``
seconds) never show the screen at all, which avoids a flash.  In the browser threads are not
available: one frame is drawn first and the call then runs inline.
"""

from __future__ import annotations

import asyncio
import math
import sys
import threading
import time
from collections.abc import Callable
from typing import Any, Optional, TypeVar

import pygame

from game import display, gfx, pygame_ui
from game.i18n import t
from shared import web

T = TypeVar("T")

SHOW_AFTER = 0.25  # seconds a call may take before the loading screen appears
SPOKES = 10


def _quit() -> None:
    if web.IS_WEB:  # a web page can't close itself
        return
    pygame.quit()
    sys.exit()


def draw(backdrop: Optional[pygame.Surface], message: str, elapsed: float) -> None:
    """Draw one frame of the loading screen (the dimmed ``backdrop``, a box, a spinner and the message)."""
    screen = display.canvas()
    if backdrop is not None and backdrop.get_size() == screen.get_size():
        screen.blit(backdrop, (0, 0))
    else:  # no backdrop, or the window was resized meanwhile
        screen.fill((20, 20, 35))
    pygame_ui.dim_overlay(screen, 170)
    sw, sh = screen.get_size()
    label = pygame_ui.fit_text(message, min(420, sw - 80), 24)
    box = pygame.Rect(0, 0, max(260, label.get_width() + 60), 170)
    box.center = (sw // 2, sh // 2)
    pygame_ui.draw_rounded_rect(screen, (30, 30, 48), box, radius=18, border=2, border_color=(100, 100, 180))

    cx, cy = box.centerx, box.y + 62
    head = elapsed * 9.0  # the bright spoke travels around the ring
    for i in range(SPOKES):
        angle = 2 * math.pi * i / SPOKES - math.pi / 2
        strength = ((head - i) % SPOKES) / SPOKES  # 0 = just lit, 1 = faded out
        shade = int(255 - 175 * strength)
        gfx.circle(screen, (shade, shade, 255 if strength < 0.5 else 200),
                   (cx + math.cos(angle) * 26, cy + math.sin(angle) * 26), 5 - 2 * strength)
    pygame_ui.blit_center(screen, label, (box.centerx, box.bottom - 42))


async def run(func: Callable[..., T], *args: Any, message: "str | Callable[[], str] | None" = None) -> T:
    """Call ``func(*args)`` and return its result (or raise what it raised), showing a loading screen if slow.

    ``message`` may be a function, re-evaluated every frame, for text that changes (a download percentage).
    """
    text = message or t("loading.connecting")
    if web.IS_WEB:
        draw(None, text() if callable(text) else text, 0.0)
        display.present()
        await asyncio.sleep(0)  # let the browser paint before the call blocks it
        return func(*args)

    box: dict[str, Any] = {}

    def worker() -> None:
        try:
            box["result"] = func(*args)
        except BaseException as exc:  # handed back to the caller below
            box["error"] = exc

    thread = threading.Thread(target=worker, daemon=True)  # daemon: quitting must not wait for the network
    thread.start()

    backdrop: Optional[pygame.Surface] = None
    start = time.perf_counter()
    clock = pygame.time.Clock()
    while thread.is_alive():
        elapsed = time.perf_counter() - start
        for event in display.events():
            if event.type == pygame.QUIT:
                _quit()
        if elapsed >= SHOW_AFTER:
            if backdrop is None:
                backdrop = display.canvas().copy()  # the screen as it was, before our first frame
            draw(backdrop, text() if callable(text) else text, elapsed)
            display.present()
        clock.tick(display.FPS or 60)
        await asyncio.sleep(0)
    thread.join()
    if "error" in box:
        raise box["error"]
    return box["result"]
