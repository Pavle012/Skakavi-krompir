"""Drawing the playfield (pipes, pickups, potato, ghosts, HUD)."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache
from typing import Optional

import pygame

from game import fonts, fx, gfx, powerfx, sim
from game.i18n import t

SKY = (66, 183, 237)
_EFFECT_LABELS = {"shield": "effect.shield_name", "boost": "effect.boost", "slow": "effect.slow"}
WHITE = (255, 255, 255)


class FloatingText:
    """Short text that pops in, drifts up and fades (pickup feedback)."""

    def __init__(self, text: str, x: float, y: float, color=WHITE, life: float = 1.1):
        self.text, self.x, self.y, self.color = text, x, y, color
        self.life = self.max_life = life

    def update(self, dt: float) -> bool:
        self.y -= 55 * dt
        self.life -= dt
        return self.life > 0

    def draw(self, screen: pygame.Surface, oy: int = 0) -> None:
        age = self.max_life - self.life
        pop = 0.55 + 0.45 * fx.ease_out_back(age / 0.2) if age < 0.2 and not fx.lite() else 1.0
        font = fonts.font(30)
        text = font.render(self.text, True, self.color)
        shadow = font.render(self.text, True, (15, 15, 35))
        size = (max(1, int(text.get_width() * pop)), max(1, int(text.get_height() * pop)))
        if pop != 1.0:
            text, shadow = gfx.smoothscale(text, size), gfx.smoothscale(shadow, size)
        alpha = int(255 * max(0.0, min(1.0, self.life / self.max_life * 2.0)))
        text.set_alpha(alpha)
        shadow.set_alpha(alpha)
        rect = text.get_rect(center=(self.x, self.y + oy))
        for dx, dy in ((2, 2),) if fx.lite() else ((2, 2), (-1, 2), (2, -1)):
            screen.blit(shadow, rect.move(dx, dy))
        screen.blit(text, rect)


class SpriteCache:
    """Rotated copies of the potato sprite, cached per whole degree.

    ``sprite`` is the logical-size picture; ``source`` (optional) is the same picture at its full resolution,
    which is what sharp rendering shrinks to the real pixel size instead of enlarging ``sprite``.
    """

    def __init__(self, sprite: pygame.Surface, source: Optional[pygame.Surface] = None):
        self.sprite = sprite
        self.source = source if source is not None else sprite
        self._rotated: dict[tuple[int, int], pygame.Surface] = {}
        self._scale = 1.0
        self._upright: Optional[pygame.Surface] = None

    def get(self, angle: float, alpha: int = 255) -> pygame.Surface:
        scale = gfx.scale()
        if scale != self._scale:  # the render scale changed: start over at the new size
            self._rotated.clear()
            self._upright = None
            self._scale = scale
        key = (round(angle), alpha)
        surf = self._rotated.get(key)
        if surf is None:
            if gfx.active():
                if self._upright is None:
                    w, h = self.sprite.get_size()
                    pixels = pygame.transform.smoothscale(self.source, (max(1, round(w * scale)), max(1, round(h * scale))))
                    self._upright = gfx.Hi.adopt(pixels, scale, (w, h))
                surf = gfx.rotate(self._upright, key[0])
            else:
                surf = pygame.transform.rotate(self.sprite, key[0])
            if alpha < 255:
                surf.set_alpha(alpha)
            self._rotated[key] = surf
        return surf


@dataclass
class RemotePlayer:
    """Another player. ``dist`` is how far they have travelled through the world (px), so they are drawn at
    their real place in it: ahead of you to the right, behind you to the left."""

    name: str
    dist: float
    y: float
    rot: float
    sprites: Optional["SpriteCache"] = None  # their own potato (falls back to ours)
    highlight: bool = False                  # the player being spectated: drawn solid


@dataclass
class View:
    """Everything needed to draw one frame."""

    run: sim.Run
    alpha: float
    sprites: SpriteCache
    pipe_color: tuple[int, int, int]
    mode_label: str
    particles: object = None
    texts: list = field(default_factory=list)
    ghost: Optional[sim.Run] = None
    ghost_label: str = ""
    remotes: list = field(default_factory=list)
    self_label: str = ""   # multiplayer: a tag above your own potato
    hide_potato: bool = False
    replay_info: Optional[dict] = None   # paused, speed, frame, total, markers
    hint: str = ""
    record_banner: str = ""
    powerfx: Optional[powerfx.PowerupFX] = None
    time: float = 0.0
    oy: int = 0  # vertical offset of the 600px playfield inside the drawing surface


_tint_cache: dict[tuple[int, int], pygame.Surface] = gfx.scaled_cache({})
DANGER = (200, 40, 60)


@lru_cache(maxsize=200)
def _rendered(font: pygame.font.Font, text: str, color: tuple) -> pygame.Surface:
    """Font rendering is slow in the browser and HUD text rarely changes."""
    return font.render(text, True, color)


gfx.on_scale_change(_rendered.cache_clear)


def _text(screen: pygame.Surface, size: int, text: str, color, pos, anchor: str = "topleft", alpha: int = 255) -> None:
    """HUD text with a soft drop shadow so it stays readable on top of pipes."""
    font = fonts.font(size)
    main = _rendered(font, text, tuple(color))
    shadow = _rendered(font, text, (10, 20, 45))
    if alpha < 255:
        main, shadow = main.copy(), shadow.copy()
        main.set_alpha(alpha)
        shadow.set_alpha(alpha)
    rect = main.get_rect(**{anchor: pos})
    for dx, dy in ((2, 2), (1, 2), (2, 1)):
        screen.blit(shadow, rect.move(dx, dy))
    screen.blit(main, rect)


def _draw_out_of_bounds(screen: pygame.Surface, oy: int, t: float) -> None:
    """Tint the zones above and below the playfield (leaving the field ends the run) and mark its edges."""
    width, height = screen.get_size()
    bottom = oy + sim.HEIGHT
    if oy <= 0 and height <= bottom:
        return
    for top, band in ((0, oy), (bottom, height - bottom)):
        if band <= 0:
            continue
        tint = _tint_cache.get((width, band))
        if tint is None:
            tint = gfx.surface((width, band), pygame.SRCALPHA)
            tint.fill((*DANGER, 78))
            _tint_cache[(width, band)] = tint
        screen.blit(tint, (0, top))
    shift = int(t * 40) % 30
    for edge in (oy - 1, bottom):  # dashed, slowly crawling boundary
        for x in range(-30 + shift, width, 30):
            gfx.line(screen, (255, 150, 150), (x, edge), (x + 18, edge), 3)


def draw_world(screen: pygame.Surface, v: View) -> None:
    """Draw everything on ``screen`` (the whole canvas); the playfield starts ``v.oy`` pixels from the top."""
    run = v.run
    oy = v.oy
    width, height = screen.get_size()
    screen.fill(SKY)
    scroll = run.prev_scroll + (run.scroll - run.prev_scroll) * v.alpha
    y = run.prev_y + (run.y - run.prev_y) * v.alpha

    for pipe in run.visible_pipes(width):
        x = int(pipe.x + scroll)
        bottom_y = int(pipe.bottom_top) + oy
        gfx.rect(screen, v.pipe_color, (x, 0, sim.PIPE_W, int(pipe.top_bottom) + oy))  # pipes run on past the field
        gfx.rect(screen, v.pipe_color, (x, bottom_y, sim.PIPE_W, height - bottom_y))

    for p in run.visible_pickups(width):
        powerfx.draw_pickup(screen, p.x + scroll, p.y + oy, p.type_data, v.time)

    _draw_out_of_bounds(screen, oy, v.time)

    if v.powerfx is not None:
        v.powerfx.draw_back(screen, run, oy)

    if v.particles is not None:
        v.particles.draw(screen, oy)

    if v.ghost is not None and not v.ghost.dead:
        g = v.ghost
        gx = sim.PLAYER_X + 39 + (scroll - g.scroll)
        if -80 < gx < width + 80:
            img = v.sprites.get(g.angle, 110)
            screen.blit(img, img.get_rect(center=(gx, g.y + 29 + oy)))
            _text(screen, 16, v.ghost_label, WHITE, (gx, g.y - 8 + oy), "center")

    for rp in v.remotes:
        rx = sim.PLAYER_X + rp.dist + scroll  # world position relative to ours; `scroll` is -(our distance)
        if not -120 < rx < width + 120:
            continue
        img = (rp.sprites or v.sprites).get(rp.rot, 255 if rp.highlight else 150)
        screen.blit(img, img.get_rect(center=(rx + 39, rp.y + 29 + oy)))
        _text(screen, 18, rp.name, WHITE, (rx + 39, rp.y - 10 + oy), "center")

    center = (sim.PLAYER_X + sim.SPRITE_W / 2, y + sim.SPRITE_H / 2 + oy)
    if not v.hide_potato:
        if v.powerfx is not None:
            v.powerfx.draw_trail(screen, v.sprites, run, oy)
        img = v.sprites.get(run.angle)
        screen.blit(img, img.get_rect(center=center))
        if v.self_label:
            _text(screen, 18, v.self_label, (255, 230, 120), (center[0], y - 10 + oy), "center")
    if v.powerfx is not None:
        v.powerfx.draw_front(screen, run, center, oy)
        v.powerfx.draw_tint(screen)

    for ft in v.texts:
        ft.draw(screen, oy)
    _draw_hud(screen, v)


def _draw_hud(screen: pygame.Surface, v: View) -> None:
    run = v.run
    oy = v.oy
    width = screen.get_width()
    bottom = sim.HEIGHT + oy  # bottom edge of the playfield
    _text(screen, 36, t("hud.points", points=run.points), WHITE, (width - 10, 10 + oy), "topright")
    _text(screen, 18, v.mode_label, WHITE, (10, 10 + oy))

    if run.cfg.game_mode == "Time Attack":
        color = (255, 110, 110) if run.time_left < 10 else WHITE
        _text(screen, 36, t("hud.time", seconds=int(run.time_left)), color, (width // 2, 10 + oy), "midtop")

    powerfx.draw_effect_hud(screen, run, v.time, lambda kind: t(_EFFECT_LABELS.get(kind, "effect.shield_name")), oy)

    info = v.replay_info
    if info:
        status = t("replay.paused") if info["paused"] else t("replay.playing")
        _text(screen, 18, t("replay.status", status=status, speed=info["speed"]), (255, 255, 0), (10, bottom - 30))
        bar = pygame.Rect(20, bottom - 50, width - 40, 10)
        gfx.rect(screen, (100, 100, 100), bar, border_radius=5)
        total = max(1, info["total"])
        progress = min(1.0, info["frame"] / total)
        gfx.rect(screen, (255, 255, 0), (bar.x, bar.y, int(bar.w * progress), bar.h), border_radius=5)
        for frame in info["markers"]:
            gfx.circle(screen, WHITE, (int(bar.x + frame / total * bar.w), bar.y + 5), 2)
        _text(screen, 18, t("replay.help"), WHITE, (width - 10, bottom - 30), "topright")
        return
    # Two stacked lines at the bottom centre: the control hint (first seconds only) above the records line.
    if v.record_banner:
        _text(screen, 20, v.record_banner, (255, 230, 120), (width // 2, bottom - 8), "midbottom")
    if v.hint:
        _text(screen, 18, v.hint, WHITE, (width // 2, bottom - 42), "midbottom", alpha=210)
