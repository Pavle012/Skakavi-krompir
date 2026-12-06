"""Font cache: loading a font file every frame is slow, so fonts are created once."""

import os

import pygame

from shared import dependencies

_cache: dict[tuple[str, int], pygame.font.Font] = {}


def font(size: int) -> pygame.font.Font:
    """The game font at ``size`` (honours a user-uploaded font)."""
    path = dependencies.get_font_path()
    key = (path, size)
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


def render(text: str, size: int, color=(255, 255, 255)) -> pygame.Surface:
    return font(size).render(text, True, color)
