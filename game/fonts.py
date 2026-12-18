"""Font cache: loading a font file every frame is slow, so fonts are created once."""

import os
from typing import Union

import pygame

from game import gfx
from shared import dependencies


class HiFont:
    """A font drawn at the canvas's real resolution; ``render`` gives a sharp ``gfx.Hi`` surface.

    Sizes are logical (the same numbers as for a plain font), so layout code needs no changes.
    """

    def __init__(self, path: str, size: int, scale: float):
        self.scale = scale
        try:
            self._font = pygame.font.Font(path, max(1, round(size * scale)))
        except (OSError, pygame.error):
            fallback = os.path.join(dependencies.get_assets_dir(), "font.ttf")
            self._font = pygame.font.Font(fallback, max(1, round(size * scale)))

    def render(self, text: str, antialias: bool, color, background=None) -> gfx.Hi:
        pixels = self._font.render(text, antialias, color, background) if background is not None \
            else self._font.render(text, antialias, color)
        return gfx.Hi.adopt(pixels, self.scale)

    def size(self, text: str) -> tuple[int, int]:
        w, h = self._font.size(text)
        return max(1, round(w / self.scale)), max(1, round(h / self.scale))

    def get_height(self) -> int:
        return max(1, round(self._font.get_height() / self.scale))

    def get_linesize(self) -> int:
        return max(1, round(self._font.get_linesize() / self.scale))


AnyFont = Union[pygame.font.Font, HiFont]

_cache: dict[tuple[str, int], pygame.font.Font] = {}
_hi_cache: dict[tuple[str, int], HiFont] = {}
_hi_scale = 1.0


def font(size: int) -> AnyFont:
    """The game font at ``size`` (honours a user-uploaded font)."""
    global _hi_scale
    path = dependencies.get_font_path()
    key = (path, size)
    if gfx.active():
        scale = gfx.scale()
        if scale != _hi_scale:  # the render scale changed: the old sharp fonts are no use any more
            _hi_cache.clear()
            _hi_scale = scale
        hi = _hi_cache.get(key)
        if hi is None:
            hi = _hi_cache[key] = HiFont(path, size, scale)
        return hi
    cached = _cache.get(key)
    if cached is None:
        try:
            cached = pygame.font.Font(path, size)
        except (OSError, pygame.error):
            cached = pygame.font.Font(os.path.join(dependencies.get_assets_dir(), "font.ttf"), size)
        _cache[key] = cached
    return cached


def clear() -> None:
    """Forget cached fonts (call after the user uploads a new font file)."""
    _cache.clear()
    _hi_cache.clear()


def render(text: str, size: int, color=(255, 255, 255)) -> pygame.Surface:
    return font(size).render(text, True, color)
