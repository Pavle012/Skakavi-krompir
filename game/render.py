"""Drawing the playfield (pipes, pickups, potato, ghosts, HUD)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import pygame

from game import fonts, sim
from game.i18n import t

SKY = (66, 183, 237)
WHITE = (255, 255, 255)


class FloatingText:
    """Short text that drifts up and fades (pickup feedback)."""

    def __init__(self, text: str, x: float, y: float, color=WHITE, life: float = 1.0):
        self.text, self.x, self.y, self.color = text, x, y, color
        self.life = self.max_life = life

    def update(self, dt: float) -> bool:
        self.y -= 60 * dt
        self.life -= dt
        return self.life > 0

    def draw(self, screen: pygame.Surface) -> None:
        surf = fonts.font(24).render(self.text, True, self.color)
        surf.set_alpha(int(255 * max(0.0, min(1.0, self.life / self.max_life * 1.5))))
        screen.blit(surf, (self.x, self.y))


class SpriteCache:
    """Rotated copies of the potato sprite, cached per whole degree."""

    def __init__(self, sprite: pygame.Surface):
        self.sprite = sprite
        self._rotated: dict[tuple[int, int], pygame.Surface] = {}

    def get(self, angle: float, alpha: int = 255) -> pygame.Surface:
        key = (round(angle), alpha)
        surf = self._rotated.get(key)
        if surf is None:
            surf = pygame.transform.rotate(self.sprite, key[0])
            if alpha < 255:
                surf.set_alpha(alpha)
            self._rotated[key] = surf
        return surf


@dataclass
class RemotePlayer:
    name: str
    x: float
    y: float
    rot: float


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
    hide_potato: bool = False
    replay_info: Optional[dict] = None   # paused, speed, frame, total, markers
    hint: str = ""
    record_banner: str = ""


def draw_world(screen: pygame.Surface, v: View) -> None:
    run = v.run
    screen.fill(SKY)
    scroll = run.prev_scroll + (run.scroll - run.prev_scroll) * v.alpha
    y = run.prev_y + (run.y - run.prev_y) * v.alpha

    for pipe in run.visible_pipes():
        x = int(pipe.x + scroll)
        pygame.draw.rect(screen, v.pipe_color, (x, 0, sim.PIPE_W, int(pipe.top_bottom)))
        pygame.draw.rect(screen, v.pipe_color, (x, int(pipe.bottom_top), sim.PIPE_W, sim.HEIGHT - int(pipe.bottom_top)))

    for p in run.visible_pickups():
        rect = pygame.Rect(int(p.x + scroll), int(p.y), sim.PICKUP_SIZE, sim.PICKUP_SIZE)
        pygame.draw.rect(screen, p.color, rect, border_radius=15)
        pygame.draw.circle(screen, WHITE, rect.center, 5)

    if v.particles is not None:
        v.particles.draw(screen)

    if v.ghost is not None and not v.ghost.dead:
        g = v.ghost
        gx = sim.PLAYER_X + 39 + (scroll - g.scroll)
        if -80 < gx < sim.WIDTH + 80:
            img = v.sprites.get(g.angle, 110)
            screen.blit(img, img.get_rect(center=(gx, g.y + 29)))
            label = fonts.font(16).render(v.ghost_label, True, WHITE)
            screen.blit(label, label.get_rect(center=(gx, g.y - 8)))

    for rp in v.remotes:
        img = v.sprites.get(rp.rot, 150)
        screen.blit(img, img.get_rect(center=(rp.x + 39, rp.y + 29)))
        label = fonts.font(18).render(rp.name, True, WHITE)
        screen.blit(label, label.get_rect(center=(rp.x + 39, rp.y - 10)))

    if not v.hide_potato:
        img = v.sprites.get(run.angle)
        center = (sim.PLAYER_X + sim.SPRITE_W / 2, y + sim.SPRITE_H / 2)
        screen.blit(img, img.get_rect(center=center))
        if run.effect_active("invincibility"):
            pulse = (pygame.time.get_ticks() // 100) % 5
            pygame.draw.circle(screen, (0, 255, 255), (int(center[0]), int(center[1])), 30 + pulse, 3)

    for ft in v.texts:
        ft.draw(screen)
    _draw_hud(screen, v)


def _draw_hud(screen: pygame.Surface, v: View) -> None:
    run = v.run
    points = fonts.font(36).render(t("hud.points", points=run.points), True, WHITE)
    screen.blit(points, (sim.WIDTH - points.get_width() - 10, 10))
    screen.blit(fonts.font(18).render(v.mode_label, True, WHITE), (10, 10))

    if run.cfg.game_mode == "Time Attack":
        color = (255, 100, 100) if run.time_left < 10 else WHITE
        timer = fonts.font(36).render(t("hud.time", seconds=int(run.time_left)), True, color)
        screen.blit(timer, (sim.WIDTH // 2 - timer.get_width() // 2, 10))

    y = 36
    for name, eff in run.effects.items():
        remaining = max(0.0, eff["end"] - run.sim_time)
        label = fonts.font(16).render(f"{t('effect.' + name)} {remaining:.0f}s", True, WHITE)
        screen.blit(label, (10, y))
        y += 20

    if v.record_banner:
        banner = fonts.font(20).render(v.record_banner, True, (255, 230, 120))
        screen.blit(banner, (sim.WIDTH // 2 - banner.get_width() // 2, sim.HEIGHT - 34))

    info = v.replay_info
    if info:
        font = fonts.font(18)
        status = t("replay.paused") if info["paused"] else t("replay.playing")
        screen.blit(font.render(t("replay.status", status=status, speed=info["speed"]), True, (255, 255, 0)),
                    (10, sim.HEIGHT - 30))
        bar = pygame.Rect(20, sim.HEIGHT - 50, sim.WIDTH - 40, 10)
        pygame.draw.rect(screen, (100, 100, 100), bar, border_radius=5)
        total = max(1, info["total"])
        progress = min(1.0, info["frame"] / total)
        pygame.draw.rect(screen, (255, 255, 0), (bar.x, bar.y, int(bar.w * progress), bar.h), border_radius=5)
        for frame in info["markers"]:
            pygame.draw.circle(screen, WHITE, (int(bar.x + frame / total * bar.w), bar.y + 5), 2)
        help_text = font.render(t("replay.help"), True, WHITE)
        screen.blit(help_text, (sim.WIDTH - help_text.get_width() - 10, sim.HEIGHT - 30))
    elif v.hint:
        hint = fonts.font(18).render(v.hint, True, (255, 255, 255))
        hint.set_alpha(190)
        screen.blit(hint, (sim.WIDTH // 2 - hint.get_width() // 2, sim.HEIGHT - 30))
