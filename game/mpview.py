"""Multiplayer on-screen pieces: other players' potato skins, the player list and the spectator panel.

Pure drawing and layout; the game loop (``game/app.py``) owns the state and handles the clicks using the
rectangles these functions return.
"""

from __future__ import annotations

import io
import os
import tempfile
from dataclasses import dataclass, field
from typing import Optional

import pygame

from game import fonts, gfx, pygame_ui, render, sim
from game.i18n import t
from shared import web
from shared.multiplayer import MAX_SKIN_BYTES

STATE_COLORS = {
    "alive": (90, 220, 120),
    "dead": (235, 90, 90),
    "ready": (255, 215, 80),
    "lobby": (170, 175, 195),
}
ROW_H = 26
PANEL_PAD = 8


# ---------------------------------------------------------------------------
# Skins
# ---------------------------------------------------------------------------
def encode_skin(surface: pygame.Surface) -> Optional[bytes]:
    """Our potato as a small PNG for the other players, or ``None`` if it can't be made small enough."""
    if web.IS_WEB:  # no Pillow there
        try:
            with tempfile.TemporaryDirectory() as folder:
                path = os.path.join(folder, "skin.png")
                pygame.image.save(surface, path)
                with open(path, "rb") as fh:
                    raw = fh.read()
        except Exception as exc:
            print(f"[Multiplayer] Could not encode the potato skin: {exc}")
            return None
        return raw if len(raw) <= MAX_SKIN_BYTES else None
    try:
        from PIL import Image

        width, height = surface.get_size()
        img = Image.frombytes("RGBA", (width, height), pygame.image.tobytes(surface, "RGBA"))
        for quantize in (False, True):
            frame = img.quantize(colors=96, method=Image.Quantize.FASTOCTREE) if quantize else img
            buf = io.BytesIO()
            frame.save(buf, format="PNG", optimize=True)
            data = buf.getvalue()
            if len(data) <= MAX_SKIN_BYTES:
                return data
    except Exception as exc:  # a missing skin only means the others see the default potato
        print(f"[Multiplayer] Could not encode the potato skin: {exc}")
    return None


def decode_skin(raw: bytes) -> pygame.Surface:
    """Load another player's PNG through a file: the browser's pygame can't read images from memory."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "skin.png")
        with open(path, "wb") as fh:
            fh.write(raw)
        return pygame.image.load(path).convert_alpha()


class RemoteSkins:
    """Sprite caches for the other players' potatoes (decoded lazily, falling back to the default potato)."""

    def __init__(self, default: render.SpriteCache):
        self.default = default
        self._cache: dict[str, tuple[bytes, render.SpriteCache]] = {}

    def sprites(self, player_id: str, raw: Optional[bytes]) -> render.SpriteCache:
        if raw is None:
            return self.default
        cached = self._cache.get(player_id)
        if cached is not None and cached[0] is raw:
            return cached[1]
        try:
            full = decode_skin(raw)
            image = pygame.transform.smoothscale(full, (sim.SPRITE_W, sim.SPRITE_H))
            cache = render.SpriteCache(image, source=full)
        except Exception as exc:  # whatever another player sent, it must never end our game
            print(f"[Multiplayer] Could not load a potato skin: {exc}")
            cache = self.default
        self._cache[player_id] = (raw, cache)
        return cache

    def forget_missing(self, present_ids) -> None:
        for pid in [pid for pid in self._cache if pid not in present_ids]:
            del self._cache[pid]


# ---------------------------------------------------------------------------
# Drawing helpers
# ---------------------------------------------------------------------------
@dataclass
class Hits:
    """Clickable areas from the last drawn frame."""

    buttons: dict[str, pygame.Rect] = field(default_factory=dict)  # "ready" / "start" / "leave"
    kick: dict[str, pygame.Rect] = field(default_factory=dict)     # player id -> kick button
    rows: dict[str, pygame.Rect] = field(default_factory=dict)     # player id -> row (click to follow)


def _panel(screen: pygame.Surface, rect: pygame.Rect, alpha: int = 170) -> None:
    surf = gfx.surface(rect.size, pygame.SRCALPHA)
    gfx.rect(surf, (15, 22, 40, alpha), surf.get_rect(), border_radius=10)
    gfx.rect(surf, (255, 255, 255, 60), surf.get_rect(), width=1, border_radius=10)
    screen.blit(surf, rect.topleft)


def _label(screen, text: str, size: int, color, pos, anchor: str = "topleft", max_width: Optional[int] = None):
    surf = pygame_ui.fit_text(text, max_width, size, color) if max_width else fonts.font(size).render(text, True, color)
    screen.blit(surf, surf.get_rect(**{anchor: pos}))


def draw_player_list(screen: pygame.Surface, rows: list[dict], oy: int, *, mouse=(-1, -1), can_kick: bool = False,
                     selectable: bool = False, followed_id: Optional[str] = None,
                     hits: Optional[Hits] = None) -> Hits:
    """The player list (top right, under the score): state dot, name, state, score and, for the host, a Kick button.

    ``rows`` come from ``GameClient.roster()``.  Without ``can_kick`` the list is compact; with ``selectable`` a click
    on a row picks the player to follow.
    """
    hits = hits if hits is not None else Hits()
    if not rows:
        return hits
    width = 340 if can_kick else 290
    height = PANEL_PAD * 2 + 24 + len(rows) * ROW_H
    panel = pygame.Rect(screen.get_width() - width - 10, oy + 58, width, height)
    _panel(screen, panel)
    _label(screen, t("mp.players", count=len(rows)), 18, (255, 255, 255), (panel.x + PANEL_PAD + 2, panel.y + PANEL_PAD))

    y = panel.y + PANEL_PAD + 24
    for row in rows:
        rect = pygame.Rect(panel.x + 4, y, panel.w - 8, ROW_H - 2)
        state = row.get("state", "alive")
        color = STATE_COLORS.get(state, (255, 255, 255))
        if row["id"] == followed_id:
            gfx.rect(screen, (70, 80, 115), rect, border_radius=6)
            gfx.rect(screen, (255, 230, 120), rect, width=1, border_radius=6)
        elif selectable and not row["is_you"] and rect.collidepoint(mouse):
            gfx.rect(screen, (50, 60, 95), rect, border_radius=6)
        gfx.circle(screen, color, (rect.x + 10, rect.centery), 5)

        name = row["name"] + (f" ({t('mp.you')})" if row["is_you"] else "")
        if row.get("is_admin"):
            name += f" [{t('mp.host_tag')}]"
        name_w = 156 if can_kick else 136
        _label(screen, name, 16, (255, 230, 120) if row["is_you"] else (255, 255, 255), (rect.x + 22, rect.centery),
               "midleft", max_width=name_w)
        _label(screen, t(f"mp.state_{state}"), 14, color, (rect.x + 22 + name_w + 6, rect.centery), "midleft")
        score_right = rect.right - (54 if can_kick else 4)
        _label(screen, str(row.get("score", 0)), 16, (255, 255, 255), (score_right, rect.centery), "midright")

        if can_kick and not row["is_you"]:
            kick = pygame.Rect(rect.right - 48, rect.y + 2, 46, rect.h - 4)
            pygame_ui.draw_button(screen, kick, t("mp.kick"), (200, 60, 50), (240, 90, 70),
                                  1.0 if kick.collidepoint(mouse) else 0.0, size=13)
            hits.kick[row["id"]] = kick
        if selectable and not row["is_you"]:
            hits.rows[row["id"]] = rect
        y += ROW_H
    return hits


def draw_spectator_panel(screen: pygame.Surface, oy: int, *, status: list[str], my_ready: bool, is_host: bool,
                         mouse=(-1, -1), hits: Optional[Hits] = None, watcher: bool = False) -> Hits:
    """The small menu in the bottom-left corner shown while you are dead: Ready up, (host) Start now, Leave.

    A ``watcher`` (somebody only watching the lobby, not in it) gets just Leave.
    """
    hits = hits if hits is not None else Hits()
    buttons = [] if watcher else [("ready", t("mp.unready") if my_ready else t("lose.ready"),
                                   (230, 126, 34) if my_ready else (46, 204, 113),
                                   (211, 84, 0) if my_ready else (39, 174, 96))]
    if is_host:
        buttons.append(("start", t("mp.start_now"), (52, 152, 219), (41, 128, 185)))
    buttons.append(("leave", t("lose.stop_server") if is_host else t("pause.main_menu"), (231, 76, 60), (192, 57, 43)))

    btn_w, btn_h, gap = 200, 34, 6
    status_h = len(status) * 22
    height = PANEL_PAD * 2 + status_h + len(buttons) * (btn_h + gap) - gap + (6 if status else 0)
    bottom = min(screen.get_height(), oy + sim.HEIGHT) - 10
    panel = pygame.Rect(10, bottom - height, btn_w + PANEL_PAD * 2, height)
    _panel(screen, panel)

    y = panel.y + PANEL_PAD
    for line in status:
        _label(screen, line, 16, (255, 255, 255), (panel.x + PANEL_PAD, y), max_width=btn_w)
        y += 22
    y += 6 if status else 0
    for key, label, color, hover in buttons:
        rect = pygame.Rect(panel.x + PANEL_PAD, y, btn_w, btn_h)
        pygame_ui.draw_button(screen, rect, label, color, hover, 1.0 if rect.collidepoint(mouse) else 0.0, size=16)
        hits.buttons[key] = rect
        y += btn_h + gap
    return hits
