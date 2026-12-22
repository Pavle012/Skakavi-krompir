"""Online presence for the main menu: who is online, popups ("toasts") and missed notifications.

:class:`Hub` polls the online service (``/lobby/state``, which doubles as our "I am online" heartbeat) and turns
changes into toasts: a friend coming online, a friend request, a game invite.  Friend requests and invites stay on
the server until they are answered, so anything ignored is still listed by :meth:`Hub.missed`.
:class:`PlayersPanel` draws the "Online now" list next to the main menu buttons.

The logic (``ingest``, ``advance``, ``missed``) is separate from the drawing so it can be tested without a window.
"""

from __future__ import annotations

import asyncio
import inspect
import math
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Optional

import pygame

from game import display, fx, gfx, mpview, pygame_ui
from game.i18n import t
from game.pygame_ui import BTN_BLUE, BTN_GREEN, BTN_PURPLE, BTN_RED
from shared import friends_client, web

POLL_SECONDS = 4.0
TOAST_W = 330
SLIDE_IN, SLIDE_OUT = 0.35, 0.25
MAX_VISIBLE = 3
INFO_TTL, ACTION_TTL = 4.5, 11.0
INVITED_SECONDS = 30.0
ARRIVAL_FLASH = 1.4
UPLOAD_RETRY = 30.0

ACCENT = {"online": (46, 204, 113), "request": (52, 152, 219), "invite": (230, 126, 34),
          "missed": (255, 195, 0), "info": (150, 150, 175)}
GREY = ((88, 92, 110), (88, 92, 110))


class Poller:
    """Calls ``fn`` every ``interval`` seconds in the background and keeps the latest result in ``value``."""

    def __init__(self, fn, interval: float):
        self.fn, self.interval = fn, interval
        self.value: Any = []
        self._stop = threading.Event()
        if web.IS_WEB:
            self._task = asyncio.create_task(self._run_async())
        else:
            threading.Thread(target=self._run, daemon=True).start()

    async def _run_async(self):
        while not self._stop.is_set():
            try:
                result = self.fn()
                if inspect.isawaitable(result):  # the browser's polls are async: a blocking request freezes every frame
                    result = await result
                self.value = result
            except Exception:
                pass
            await asyncio.sleep(self.interval)

    def _run(self):
        while not self._stop.is_set():
            try:
                self.value = self.fn()
            except Exception:
                pass
            self._stop.wait(self.interval)

    def stop(self):
        self._stop.set()


@dataclass
class Toast:
    kind: str                 # "online" | "request" | "invite" | "missed" | "info"
    text: str
    ttl: float
    name: str = ""
    key: Any = None           # invite id for invites
    session_id: str = ""
    age: float = 0.0
    leaving: float = -1.0     # >= 0 once dismissed (slides out, then is removed)

    @property
    def actionable(self) -> bool:
        return self.kind in ("request", "invite")


@dataclass
class ToastView:
    toast: Toast
    rect: pygame.Rect
    primary: Optional[pygame.Rect]
    secondary: Optional[pygame.Rect]
    close: pygame.Rect


class Hub:
    """Shared state behind the online-players panel, the popups and the missed-notifications list."""

    def __init__(self, fetch: Optional[Callable[[], Any]] = None, interval: float = POLL_SECONDS,
                 clock: Callable[[], float] = time.monotonic):
        self._fetch = fetch or (friends_client.lobby_state_async if web.IS_WEB else friends_client.lobby_state)
        self.interval = interval
        self.clock = clock
        self._poller: Optional[Poller] = None
        self._last: Optional[dict] = None
        self.loaded = False
        self.players: list[dict] = []
        self.requests: list[dict] = []
        self.invites: list[dict] = []
        self.toasts: list[Toast] = []
        self.requested: set[str] = set()       # friend requests we sent (shown at once, before the server confirms)
        self.invited: dict[str, float] = {}    # name -> when we invited them to our lobby
        self.joined_at: dict[str, float] = {}  # name -> when they showed up online (drives the row flash)
        self._online_friends: set[str] = set()
        self._seen_requests: set[str] = set()
        self._seen_invites: set[int] = set()
        self._answered_requests: set[str] = set()
        self._answered_invites: set[int] = set()
        self.own_png: Optional[bytes] = None     # our potato, shown to the other online players
        self.skin_raw: dict[str, tuple[str, bytes]] = {}  # name -> (hash, PNG) of the others' potatoes
        self._skin_fetching: set[str] = set()
        self._last_upload = -1e9

    # ------------------------------------------------------------------
    # Polling
    # ------------------------------------------------------------------
    def tick(self) -> None:
        """Start/stop polling with the sign-in state and apply a fresh server answer, if there is one."""
        if not friends_client.is_signed_in():
            if self._poller is not None:
                self.stop()
            return
        if self._poller is None:
            self._poller = Poller(self._fetch, self.interval)
        state = self._poller.value
        if isinstance(state, dict) and state is not self._last:
            self._last = state
            self.ingest(state)

    def stop(self) -> None:
        """Forget everything (signed out)."""
        if self._poller is not None:
            self._poller.stop()
        fresh = Hub(self._fetch, self.interval, self.clock)
        self.__dict__.update(fresh.__dict__)

    def ingest(self, state: dict) -> None:
        """Take one ``/lobby/state`` answer: update the lists and queue popups for what is new."""
        first = not self.loaded
        before = {p.get("name") for p in self.players}
        self.players = [p for p in (state.get("players") or []) if isinstance(p, dict) and p.get("name")]
        now = self.clock()
        if not first:
            for p in self.players:
                if p["name"] not in before:
                    self.joined_at[p["name"]] = now
        friends_now = {p["name"] for p in self.players if p.get("friend")}
        if not first:
            for name in sorted(friends_now - self._online_friends):
                self._push(Toast("online", t("social.toast_online", name=name), INFO_TTL, name=name))
        self._online_friends = friends_now
        self.requested = {n for n in self.requested if any(p["name"] == n and not p.get("friend") for p in self.players)}
        self._sync_skins(state)

        listed = [r for r in (state.get("requests") or []) if isinstance(r, dict) and r.get("requester")]
        self._answered_requests &= {r["requester"] for r in listed}
        self.requests = [r for r in listed if r["requester"] not in self._answered_requests]
        for r in self.requests:
            name = r["requester"]
            if name not in self._seen_requests:
                self._seen_requests.add(name)
                if not first:
                    self._push(Toast("request", t("social.toast_request", name=name), ACTION_TTL, name=name, key=name))

        listed_inv = [i for i in (state.get("invites") or []) if isinstance(i, dict) and "id" in i]
        self._answered_invites &= {i["id"] for i in listed_inv}
        self.invites = [i for i in listed_inv if i["id"] not in self._answered_invites]
        for inv in self.invites:
            if inv["id"] not in self._seen_invites:
                self._seen_invites.add(inv["id"])
                if not first:
                    self._push(Toast("invite", t("social.toast_invite", name=inv.get("sender", "?")), ACTION_TTL,
                                     name=inv.get("sender", "?"), key=inv["id"], session_id=inv.get("session_id", "")))

        # a popup for something that is gone (answered elsewhere, game ended) has nothing left to offer
        live_requests = {r["requester"] for r in self.requests}
        live_invites = {i["id"] for i in self.invites}
        self.toasts = [x for x in self.toasts if not (
            (x.kind == "request" and x.key not in live_requests) or (x.kind == "invite" and x.key not in live_invites))]
        if first and self.missed_count:
            self._push(Toast("missed", t("social.toast_missed", count=self.missed_count), INFO_TTL))
        self.loaded = True

    def _sync_skins(self, state: dict) -> None:
        """Upload our potato when the server doesn't show it yet; fetch the ones we haven't seen."""
        me = state.get("me") if isinstance(state.get("me"), dict) else {}
        if self.own_png and me.get("skin") != friends_client.skin_hash(self.own_png) \
                and self.clock() - self._last_upload > UPLOAD_RETRY:
            self._last_upload = self.clock()
            web.spawn(friends_client.upload_skin_async if web.IS_WEB else friends_client.upload_skin, self.own_png)
        names = {p["name"] for p in self.players}
        for name in [n for n in self.skin_raw if n not in names]:
            del self.skin_raw[name]
        for p in self.players:
            name, wanted = p["name"], p.get("skin") or ""
            have = self.skin_raw.get(name)
            if wanted and (have is None or have[0] != wanted) and name not in self._skin_fetching:
                self._skin_fetching.add(name)
                web.spawn(self._fetch_skin_async if web.IS_WEB else self._fetch_skin, name)

    async def _fetch_skin_async(self, name: str) -> None:
        try:
            got = await friends_client.player_skin_async(name)
            if got:
                self.skin_raw[name] = got
        finally:
            self._skin_fetching.discard(name)

    def _fetch_skin(self, name: str) -> None:
        try:
            got = friends_client.player_skin(name)
            if got:
                self.skin_raw[name] = got
        finally:
            self._skin_fetching.discard(name)

    def player(self, name: str) -> Optional[dict]:
        return next((p for p in self.players if p["name"] == name), None)

    def action_for(self, p: dict) -> tuple[str, tuple, bool]:
        """(label, colors, enabled) of the button for a player: add friend, accept, invite..."""
        if p.get("friend"):
            if self.recently_invited(p["name"]):
                return t("social.invited"), GREY, False
            return t("social.invite"), BTN_BLUE, True
        if p.get("incoming"):
            return t("social.accept"), BTN_GREEN, True
        if p.get("requested") or p["name"] in self.requested:
            return t("social.requested"), GREY, False
        return t("social.add"), BTN_PURPLE, True

    def _push(self, toast: Toast) -> None:
        if not any(x.kind == toast.kind and x.name == toast.name and x.key == toast.key and x.text == toast.text
                   and x.leaving < 0
                   for x in self.toasts):
            self.toasts.append(toast)

    def info(self, text: str) -> None:
        self._push(Toast("info", text, INFO_TTL))

    # ------------------------------------------------------------------
    # What is missed / who is where
    # ------------------------------------------------------------------
    def missed(self) -> list[dict]:
        """Every unanswered friend request and game invite, newest first."""
        items = [{"kind": "request", "name": r["requester"], "detail": r.get("message") or "",
                  "created_at": r.get("created_at", 0)} for r in self.requests]
        items += [{"kind": "invite", "name": i.get("sender", "?"), "id": i["id"], "session_id": i.get("session_id", ""),
                   "detail": "", "created_at": i.get("created_at", 0)} for i in self.invites]
        return sorted(items, key=lambda item: -(item["created_at"] or 0))

    @property
    def missed_count(self) -> int:
        return len(self.requests) + len(self.invites)

    def friends_online(self) -> list[dict]:
        return [p for p in self.players if p.get("friend")]

    def recently_invited(self, name: str) -> bool:
        return self.clock() - self.invited.get(name, -1e9) < INVITED_SECONDS

    def mark_invited(self, name: str) -> None:
        self.invited[name] = self.clock()

    # ------------------------------------------------------------------
    # Answering (the screen updates at once, the server call runs in the background)
    # ------------------------------------------------------------------
    def send_friend_request(self, name: str) -> None:
        self.requested.add(name)

        def work() -> None:
            if not friends_client.send_friend_request(name):
                self.requested.discard(name)
        web.spawn(work)
        self.info(t("social.toast_request_sent", name=name))

    def answer_request(self, name: str, accept: bool) -> None:
        self._answered_requests.add(name)
        self.requests = [r for r in self.requests if r["requester"] != name]
        self.toasts = [x for x in self.toasts if not (x.kind == "request" and x.key == name)]
        if accept:
            for p in self.players:
                if p["name"] == name:
                    p["friend"], p["incoming"] = True, False
            self.info(t("social.toast_friends", name=name))

        def work() -> None:
            ok = friends_client.accept_friend(name) if accept else friends_client.reject_friend_request(name)
            if not ok:
                self._answered_requests.discard(name)
        web.spawn(work)

    def decline_invite(self, invite_id: int) -> None:
        self._answered_invites.add(invite_id)
        self.invites = [i for i in self.invites if i["id"] != invite_id]
        self.toasts = [x for x in self.toasts if not (x.kind == "invite" and x.key == invite_id)]
        web.spawn(friends_client.respond_game_invite, invite_id, False)

    def accept_invite(self, invite_id: int) -> Optional[str]:
        """Accept an invite; returns the lobby's session id, or ``None`` (with a notice) if the game is gone."""
        session_id = friends_client.respond_game_invite(invite_id, True)
        self._answered_invites.add(invite_id)
        self.invites = [i for i in self.invites if i["id"] != invite_id]
        self.toasts = [x for x in self.toasts if not (x.kind == "invite" and x.key == invite_id)]
        if not session_id:
            self.info(t("social.toast_game_ended"))
        return session_id

    # ------------------------------------------------------------------
    # Popups
    # ------------------------------------------------------------------
    def advance(self, dt: float, hovered: Optional[Toast] = None) -> None:
        """Age the visible popups (a hovered one waits), start sliding out expired ones and drop finished ones."""
        for toast in self.toasts[:MAX_VISIBLE]:
            if toast.leaving >= 0:
                toast.leaving += dt
            elif toast is not hovered:
                toast.age += dt
                if toast.age >= toast.ttl:
                    toast.leaving = 0.0
        self.toasts = [x for x in self.toasts if x.leaving < SLIDE_OUT]

    def layout(self, width: int) -> list[ToastView]:
        views, y = [], 64  # below the corner icons
        for toast in self.toasts[:MAX_VISIBLE]:
            h = 84 if toast.actionable else 52
            off = (1 - fx.ease_out_back(fx.clamp01(toast.age / SLIDE_IN))) * (TOAST_W + 40)
            if toast.leaving >= 0:
                off += fx.clamp01(toast.leaving / SLIDE_OUT) ** 2 * (TOAST_W + 40)
            rect = pygame.Rect(int(width - TOAST_W - 14 + off), y, TOAST_W, h)
            primary = secondary = None
            if toast.actionable:
                bw = (TOAST_W - 38) // 2
                primary = pygame.Rect(rect.x + 14, rect.bottom - 38, bw, 28)
                secondary = pygame.Rect(primary.right + 10, primary.y, bw, 28)
            views.append(ToastView(toast, rect, primary, secondary, pygame.Rect(rect.right - 26, rect.y + 6, 20, 20)))
            y += h + 10
        return views

    def handle_event(self, event, size: tuple[int, int]) -> Optional[tuple]:
        """Clicks on a popup. ``None`` = not for us, else ``(result,)`` where a truthy result ends the menu."""
        if event.type != pygame.MOUSEBUTTONDOWN or event.button != 1:
            return None
        for view in self.layout(size[0]):
            toast = view.toast
            if toast.leaving >= 0 or not view.rect.collidepoint(event.pos):
                continue
            if toast.kind == "request" and view.primary and view.primary.collidepoint(event.pos):
                self.answer_request(toast.name, True)
            elif toast.kind == "request" and view.secondary and view.secondary.collidepoint(event.pos):
                self.answer_request(toast.name, False)
            elif toast.kind == "invite" and view.primary and view.primary.collidepoint(event.pos):
                session_id = self.accept_invite(toast.key)
                return (("invite_join", session_id),) if session_id else (None,)
            elif toast.kind == "invite" and view.secondary and view.secondary.collidepoint(event.pos):
                self.decline_invite(toast.key)
            elif toast.kind == "missed" and not view.close.collidepoint(event.pos):
                toast.leaving = 0.0
                return ("notifications",)
            else:
                toast.leaving = 0.0  # dismissed: requests and invites stay in the missed list
            return (None,)
        return None

    def draw(self, screen: pygame.Surface, dt: float) -> None:
        self.tick()
        mouse = display.mouse_pos()
        hovered = next((v.toast for v in self.layout(screen.get_width()) if v.rect.collidepoint(mouse)), None)
        self.advance(dt, hovered)
        for view in self.layout(screen.get_width()):
            self._draw_toast(screen, view, mouse)

    def _draw_toast(self, screen: pygame.Surface, view: ToastView, mouse) -> None:
        toast, rect = view.toast, view.rect
        accent = ACCENT[toast.kind]
        gfx.rect(screen, (10, 12, 20), rect.move(3, 4), border_radius=12)
        pygame_ui.draw_rounded_rect(screen, (30, 32, 46), rect, radius=12, border=2, border_color=accent)
        gfx.rect(screen, accent, (rect.x + 2, rect.y + 12, 4, rect.h - 24), border_radius=2)
        icon_y = rect.y + (26 if toast.actionable else rect.h // 2)
        _draw_icon(screen, toast.kind, (rect.x + 28, icon_y), toast.age)
        screen.blit(pygame_ui.fit_text(toast.text, TOAST_W - 92, 18, (240, 240, 245)),
                    (rect.x + 52, icon_y - 11))
        if view.primary and view.secondary:
            first, second = (("social.accept", BTN_GREEN), ("social.deny", BTN_RED)) if toast.kind == "request" \
                else (("social.join", BTN_GREEN), ("social.decline", BTN_RED))
            for btn_rect, (key, colors) in ((view.primary, first), (view.secondary, second)):
                pygame_ui.draw_button(screen, btn_rect, t(key), colors[0], colors[1],
                                      1.0 if btn_rect.collidepoint(mouse) else 0.0, 16)
        close_hot = view.close.collidepoint(mouse)
        screen.blit(pygame_ui.font(16).render("x", True, (255, 255, 255) if close_hot else (140, 145, 165)),
                    (view.close.x + 6, view.close.y + 1))
        left = 1.0 - fx.clamp01(toast.age / toast.ttl)  # draining timer along the bottom edge
        gfx.rect(screen, accent, (rect.x + 14, rect.bottom - 5, int((rect.w - 28) * left), 3), border_radius=2)


def _draw_icon(screen: pygame.Surface, kind: str, center: tuple[int, int], t_now: float) -> None:
    cx, cy = center
    accent = ACCENT[kind]
    if kind == "online":  # a pulsing green dot
        pulse = 1 + 0.25 * math.sin(t_now * 7)
        gfx.circle(screen, fx.lerp_color(accent, (30, 32, 46), 0.55), (cx, cy), int(13 * pulse))
        gfx.circle(screen, accent, (cx, cy), 7)
    elif kind == "request":  # person with a plus
        gfx.circle(screen, accent, (cx - 3, cy - 5), 5)
        gfx.ellipse(screen, accent, (cx - 11, cy + 1, 16, 10))
        gfx.line(screen, (255, 255, 255), (cx + 8, cy - 4), (cx + 8, cy + 4), 2)
        gfx.line(screen, (255, 255, 255), (cx + 4, cy), (cx + 12, cy), 2)
    elif kind == "invite":  # a tiny potato that bounces
        hop = abs(math.sin(t_now * 6)) * 5
        gfx.ellipse(screen, (196, 150, 92), (cx - 11, cy - 8 - hop, 22, 17))
        gfx.circle(screen, (60, 40, 25), (cx - 3, cy - 3 - hop), 1)
        gfx.circle(screen, (60, 40, 25), (cx + 4, cy - 3 - hop), 1)
    elif kind == "missed":  # a bell
        gfx.circle(screen, accent, (cx, cy - 2), 8)
        gfx.rect(screen, accent, (cx - 8, cy - 2, 16, 8))
        gfx.circle(screen, accent, (cx, cy + 9), 3)
    else:
        gfx.circle(screen, accent, (cx, cy), 8, 2)


# ---------------------------------------------------------------------------
# The sky: everyone who is online floats around as their own potato
# ---------------------------------------------------------------------------
SPRITE_H = 56
MAX_FLOATERS = 24
CARD_W, CARD_H = 214, 104
CARD_WATCH_H = 42  # the card grows by this much when it also offers "Watch"
KEEP_OUT_X, KEEP_OUT_Y = 62, 52  # how far a potato (and its name tag) stays from a menu button
ME = "\0me"  # key of our own potato (player names can't contain a NUL)


def push_out_of(x: float, y: float, rect: pygame.Rect, margin_x: float, margin_y: float,
                bounds: tuple[int, int]) -> tuple[float, float, bool]:
    """Move the point (x, y) out of ``rect`` grown by the margins, the shortest way that stays on screen.

    Returns the new position and whether the move was horizontal (so the caller can turn a drifting potato around).
    A point that is already outside comes back unchanged.
    """
    zone = rect.inflate(margin_x * 2, margin_y * 2)
    if not zone.collidepoint(x, y):
        return x, y, False
    w, h = bounds
    options = [  # (distance, new x, new y, horizontal?)
        (x - zone.left, zone.left - 1, y, True),
        (zone.right - x, zone.right + 1, y, True),
        (y - zone.top, x, zone.top - 1, False),
        (zone.bottom - y, x, zone.bottom + 1, False),
    ]
    fits = [o for o in options if 40 <= o[1] <= w - 40 and 80 <= o[2] <= h - 40]
    dist, nx, ny, horizontal = min(fits or options, key=lambda o: o[0])
    return nx, ny, horizontal


@dataclass
class Floater:
    name: str
    x: float
    base_y: float
    vx: float
    phase: float
    born: float
    leaving: float = -1.0
    hop: float = 0.0
    bob: float = 0.0

    @property
    def me(self) -> bool:
        return self.name == ME


class PotatoSky:
    """Menu scene: each online player (and you) is a floating potato with a name tag.

    Click a potato for a small card with the button that fits (add friend, accept, invite and host).
    ``draw`` goes behind the menu buttons, ``draw_top`` (corner icons, the card) in front of them.
    Event results follow the :class:`Hub` convention: ``None`` = not handled, else ``(result,)``.
    """

    def __init__(self, hub: Hub, own: pygame.Surface, default: pygame.Surface):
        self.hub, self.own, self.default = hub, own, default
        self.floaters: list[Floater] = []
        self.rng = random.Random()
        self.t = 0.0
        self.card: Optional[str] = None
        self.card_age = 0.0
        self.blocked: list[pygame.Rect] = []   # menu buttons: clicks there are not for the potatoes
        self.size = (800, 600)
        self.hover = fx.HoverAnim()
        self._pos: dict[str, tuple[float, float, float]] = {}  # name -> (x, y, scale) as last drawn
        self._sprites: dict[str, tuple[str, pygame.Surface]] = {}

    # --- population ---
    def _sync(self, w: int, h: int) -> None:
        wanted = [ME] + [p["name"] for p in self.hub.players[:MAX_FLOATERS - 1]]
        present = {f.name for f in self.floaters if f.leaving < 0}
        for name in wanted:
            if name not in present:
                self.floaters.append(Floater(
                    name, self.rng.uniform(50, max(60, w - 50)), self.rng.uniform(90, max(100, h * 0.72)),
                    self.rng.choice((-1, 1)) * self.rng.uniform(8, 22), self.rng.uniform(0, 6.28), self.t))
        for f in self.floaters:
            if f.leaving < 0 and f.name not in wanted:
                f.leaving = 0.0
        for name in [n for n in self._sprites if n not in wanted]:
            del self._sprites[name]
        if self.card and self.card not in wanted:
            self.card = None

    def _update(self, dt: float, w: int, h: int) -> None:
        low = max(100.0, h * 0.74)
        for f in self.floaters:
            if f.leaving >= 0:
                f.leaving += dt
            f.hop = max(0.0, f.hop - dt * 1.5)
            if f.name == self.card:
                continue  # the potato you are talking to holds still
            f.x += f.vx * dt
            if f.x < 40:
                f.x, f.vx = 40, abs(f.vx)
            elif f.x > w - 40:
                f.x, f.vx = w - 40, -abs(f.vx)
            f.base_y = max(80.0, min(low, f.base_y))
            for rect in self.blocked:  # drift around the menu buttons, never behind them
                nx, ny, sideways = push_out_of(f.x, f.base_y, rect, KEEP_OUT_X, KEEP_OUT_Y, (w, h))
                ease = min(1.0, dt * 12)  # ease out, so sliding-in buttons don't make potatoes snap
                f.x, f.base_y = f.x + (nx - f.x) * ease, f.base_y + (ny - f.base_y) * ease
                if sideways:
                    f.vx = -abs(f.vx) if f.x < rect.centerx else abs(f.vx)
            f.bob = math.sin(self.t * 1.3 + f.phase) * 7
        self.floaters = [f for f in self.floaters if f.leaving < 0.35]
        for i, a in enumerate(self.floaters):  # gently push overlapping potatoes apart
            for b in self.floaters[i + 1:]:
                dx, dy = b.x - a.x, b.base_y - a.base_y
                dist = math.hypot(dx, dy)
                if 0 < dist < 76:
                    push = (76 - dist) * min(1.0, dt * 3) * 0.5
                    ux, uy = dx / dist, dy / dist
                    if a.name != self.card:
                        a.x, a.base_y = a.x - ux * push, a.base_y - uy * push
                    if b.name != self.card:
                        b.x, b.base_y = b.x + ux * push, b.base_y + uy * push
                elif dist == 0:
                    b.x += 1.0

    def _sprite(self, f: Floater) -> pygame.Surface:
        entry = None if f.me else self.hub.skin_raw.get(f.name)
        token = (f"own{id(self.own)}" if f.me else (entry[0] if entry else "default"), gfx.scale())
        cached = self._sprites.get(f.name)
        if cached and cached[0] == token:
            return cached[1]
        try:
            image = self.own if f.me else (mpview.decode_skin(entry[1]) if entry else self.default)
        except Exception:  # a broken skin must never break the menu
            image = self.default
        width = max(8, int(image.get_width() * SPRITE_H / max(1, image.get_height())))
        sprite = gfx.sharp(image, (width, SPRITE_H))
        self._sprites[f.name] = (token, sprite)
        return sprite

    # --- geometry ---
    def _icons(self, w: int) -> dict[str, pygame.Rect]:
        bell = pygame.Rect(w - 54, 10, 44, 44)
        icons = {"bell": bell}
        if friends_client.is_signed_in():
            icons["pill"] = pygame.Rect(bell.x - 10 - 104, 15, 104, 34)
        return icons

    def _can_watch(self, name: str) -> bool:
        """A friend who is hosting a lobby, or anybody who is playing solo, can be watched from here."""
        player = self.hub.player(name)
        return bool(player and (player.get("session") or player.get("playing")))

    def _card_rect(self, name: str) -> pygame.Rect:
        x, y, _scale = self._pos.get(name, (self.size[0] / 2, self.size[1] / 2, 1.0))
        w, h = self.size
        rect = pygame.Rect(0, 0, CARD_W, CARD_H + (CARD_WATCH_H if self._can_watch(name) else 0))
        rect.centerx = int(max(8 + CARD_W // 2, min(w - 8 - CARD_W // 2, x)))
        rect.top = int(y + SPRITE_H / 2 + 36)
        if rect.bottom > h - 8:
            rect.bottom = int(y - SPRITE_H / 2 - 10)
        return rect

    @staticmethod
    def _card_button(card: pygame.Rect) -> pygame.Rect:
        return pygame.Rect(card.x + 12, card.bottom - 46, card.w - 24, 34)

    @staticmethod
    def _watch_button(card: pygame.Rect) -> pygame.Rect:
        return pygame.Rect(card.x + 12, card.bottom - 46 - CARD_WATCH_H, card.w - 24, 34)

    def _hit(self, pos) -> Optional[str]:
        for f in sorted(self.floaters, key=lambda fl: -self._pos.get(fl.name, (0, 0, 1))[1]):
            if f.leaving >= 0 or f.name not in self._pos:
                continue
            x, y, scale = self._pos[f.name]
            sprite = self._sprites.get(f.name)
            half_w = (sprite[1].get_width() if sprite else 40) / 2 * scale + 6
            if pygame.Rect(x - half_w, y - SPRITE_H / 2 * scale - 4, half_w * 2, SPRITE_H * scale + 34).collidepoint(pos):
                return f.name
        return None

    # --- events ---
    def handle_event(self, event, size: tuple[int, int]) -> Optional[tuple]:
        self.size = size
        signed_in = friends_client.is_signed_in()
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE and self.card:
                self.card = None
                return (None,)
            if event.key == pygame.K_o:
                return ("players" if signed_in else "sign_in",)
            if event.key == pygame.K_n:
                return ("notifications" if signed_in else "sign_in",)
            return None
        if event.type != pygame.MOUSEBUTTONDOWN or event.button != 1:
            return None
        icons = self._icons(size[0])
        if icons["bell"].collidepoint(event.pos):
            return ("notifications" if signed_in else "sign_in",)
        if "pill" in icons and icons["pill"].collidepoint(event.pos):
            return ("players",)
        if self.card:
            card = self._card_rect(self.card)
            if card.collidepoint(event.pos):
                return self._card_action(event.pos, card)
        if any(r.collidepoint(event.pos) for r in self.blocked):
            self.card = None
            return None
        name = self._hit(event.pos)
        if name == ME:
            for f in self.floaters:
                if f.me:
                    f.hop = 1.0  # a little hop
            self.card = None
            return (None,)
        if name:
            self.card, self.card_age = (None if name == self.card else name), 0.0
            return (None,)
        if self.card:
            self.card = None
        return None

    def _card_action(self, pos, card: pygame.Rect) -> tuple:
        player = self.hub.player(self.card or "")
        if (player is not None and (player.get("session") or player.get("playing"))
                and self._watch_button(card).collidepoint(pos)):
            self.card = None
            if player.get("session"):
                return (("spectate", player["session"]),)
            return (("watch_live", player["name"]),)
        if player is None or not self._card_button(card).collidepoint(pos):
            return (None,)
        _label, _colors, enabled = self.hub.action_for(player)
        if not enabled:
            return (None,)
        if player.get("friend"):
            self.card = None
            return (("host_invite", player["name"]),)
        if player.get("incoming"):
            self.hub.answer_request(player["name"], True)
        else:
            self.hub.send_friend_request(player["name"])
        return (None,)

    # --- drawing ---
    def draw(self, screen: pygame.Surface, dt: float) -> None:
        w, h = screen.get_size()
        self.size = (w, h)
        self.t += dt
        self.hub.tick()
        self._sync(w, h)
        self._update(dt, w, h)
        mouse = display.mouse_pos()
        hover_name = None if any(r.collidepoint(mouse) for r in self.blocked) else self._hit(mouse)
        for f in sorted(self.floaters, key=lambda fl: fl.base_y):
            self._draw_floater(screen, f, dt, f.name == hover_name or f.name == self.card)

    def _draw_floater(self, screen: pygame.Surface, f: Floater, dt: float, hot: bool) -> None:
        sprite = self._sprite(f)
        player = None if f.me else self.hub.player(f.name)
        y = f.base_y + f.bob
        drop = fx.clamp01((self.t - f.born) / 0.9)
        if drop < 1:  # arrives from above with a little overshoot
            y = fx.lerp(-70, y, fx.ease_out_back(drop))
        if f.hop:
            y -= math.sin(f.hop * math.pi) * 46
        scale = (1 + 0.2 * self.hover.update(f.name, hot, dt)) * (1 - fx.clamp01(f.leaving / 0.35))
        if scale <= 0.02:
            return
        self._pos[f.name] = (f.x, y, scale)
        friend = bool(player and player.get("friend"))
        flash = 1 - (self.hub.clock() - self.hub.joined_at.get(f.name, -1e9)) / ARRIVAL_FLASH
        if flash > 0:  # ring that expands around somebody who just arrived
            ring = fx.lerp_color((46, 204, 113) if friend else (255, 255, 255), (190, 225, 250), 1 - fx.clamp01(flash))
            gfx.circle(screen, ring, (int(f.x), int(y)), int(30 + (1 - flash) * 50), 3)
        angle = 0.0 if fx.lite() else math.sin(self.t * 0.9 + f.phase) * 9 + f.vx * 0.3 + (f.hop * 25 if f.me else 0)
        image = gfx.rotozoom(sprite, angle, scale)
        screen.blit(image, image.get_rect(center=(int(f.x), int(y))))

        text = t("social.you") if f.me else f.name
        border = (255, 205, 60) if f.me else ((46, 204, 113) if friend else (140, 160, 200))
        label = pygame_ui.fit_text(text, 110, 14, (250, 250, 255) if hot or f.me else (225, 230, 245))
        extra = 12 if player and player.get("hosting") else 0
        tag = pygame.Rect(0, 0, label.get_width() + 18 + extra, 21)
        tag.center = (int(f.x), int(y + SPRITE_H * scale / 2 + 12))
        pygame_ui.draw_rounded_rect(screen, (28, 32, 50) if not hot else (44, 50, 78), tag, radius=10, border=2,
                                    border_color=border)
        screen.blit(label, (tag.x + 9 + extra, tag.y + (tag.h - label.get_height()) // 2))
        if extra:  # orange dot: hosting a game
            gfx.circle(screen, (255, 160, 60), (tag.x + 12, tag.centery), 4)

    def draw_top(self, screen: pygame.Surface, dt: float) -> None:
        w = screen.get_width()
        mouse = display.mouse_pos()
        signed_in = friends_client.is_signed_in()
        icons = self._icons(w)
        bell = icons["bell"]
        count = self.hub.missed_count
        hot = bell.collidepoint(mouse)
        gfx.circle(screen, (58, 66, 104) if hot else (34, 38, 60), bell.center, 22)
        gfx.circle(screen, (150, 170, 235) if hot else (96, 120, 190), bell.center, 22, 2)
        cx, cy = bell.center
        if signed_in:
            shake = math.sin(self.t * 18) * 2 if count and (self.t % 3) < 0.5 else 0
            cx += int(shake)
            col = (255, 214, 90) if count else (225, 230, 245)
            gfx.circle(screen, col, (cx, cy - 3), 8)
            gfx.polygon(screen, col, [(cx - 8, cy - 3), (cx + 8, cy - 3), (cx + 12, cy + 7), (cx - 12, cy + 7)])
            gfx.circle(screen, col, (cx, cy + 10), 3)
        else:  # not signed in: the icon is a person that opens the sign-in
            gfx.circle(screen, (225, 230, 245), (cx, cy - 5), 6)
            gfx.ellipse(screen, (225, 230, 245), (cx - 11, cy + 3, 22, 14))
        if signed_in and count:
            bub = pygame_ui.font(16).render(str(min(count, 99)), True, (255, 255, 255))
            brect = bub.get_rect(center=(bell.right - 4, bell.top + 4)).inflate(10, 4)
            brect.width = max(brect.width, brect.height)
            pygame_ui.draw_rounded_rect(screen, (231, 60, 60), brect, radius=brect.h // 2, border=2,
                                        border_color=(255, 255, 255))
            screen.blit(bub, bub.get_rect(center=brect.center))
        tip = None
        if hot:
            tip = t("social.tip_notifications") if signed_in else t("social.sign_in")
        pill = icons.get("pill")
        if pill is not None:
            phot = pill.collidepoint(mouse)
            pygame_ui.draw_rounded_rect(screen, (58, 66, 104) if phot else (34, 38, 60), pill, radius=17, border=2,
                                        border_color=(150, 170, 235) if phot else (96, 120, 190))
            pulse = 1 + 0.2 * math.sin(self.t * 4)
            gfx.circle(screen, (46, 204, 113), (pill.x + 18, pill.centery), int(5 * pulse))
            screen.blit(pygame_ui.fit_text(t("social.online_count", n=len(self.hub.players) + 1), pill.w - 40, 16,
                                           (235, 240, 250)), (pill.x + 30, pill.y + 8))
            if phot:
                tip = t("social.tip_players")
        if tip:
            surf = pygame_ui.font(15).render(tip, True, (245, 247, 252))
            box = surf.get_rect(midtop=(min(w - surf.get_width() // 2 - 14, bell.centerx), bell.bottom + 8)).inflate(16, 8)
            pygame_ui.draw_rounded_rect(screen, (24, 26, 40), box, radius=8, border=1, border_color=(96, 120, 190))
            screen.blit(surf, surf.get_rect(center=box.center))
        self._draw_card(screen, dt, mouse)

    def _draw_card(self, screen: pygame.Surface, dt: float, mouse) -> None:
        player = self.hub.player(self.card or "")
        if not self.card or player is None or self.card not in self._pos:
            return
        self.card_age += dt
        rect = self._card_rect(self.card).move(0, int((1 - fx.ease_out_cubic(fx.clamp01(self.card_age / 0.18))) * 10))
        friend = bool(player.get("friend"))
        gfx.rect(screen, (10, 12, 20), rect.move(3, 4), border_radius=12)
        pygame_ui.draw_rounded_rect(screen, (28, 32, 50), rect, radius=12, border=2,
                                    border_color=(46, 204, 113) if friend else (96, 120, 190))
        screen.blit(pygame_ui.fit_text(player["name"], rect.w - 28, 20, (245, 246, 252)), (rect.x + 14, rect.y + 10))
        status = (t("social.hosting") if player.get("hosting") else t("social.playing") if player.get("playing")
                  else t("social.friend") if friend else t("social.status_stranger"))
        screen.blit(pygame_ui.font(14).render(status, True, (255, 170, 90) if player.get("hosting") else (150, 210, 170)),
                    (rect.x + 14, rect.y + 36))
        if player.get("session") or player.get("playing"):
            watch = self._watch_button(rect)
            pygame_ui.draw_button(screen, watch, t("mp.watch"), (230, 126, 34), (211, 84, 0),
                                  self.hover.update("card-watch", watch.collidepoint(mouse), dt), 17, (255, 255, 255))
        label, colors, enabled = self.hub.action_for(player)
        btn = self._card_button(rect)
        pygame_ui.draw_button(screen, btn, label, colors[0], colors[1],
                              self.hover.update("card-btn", enabled and btn.collidepoint(mouse), dt), 17,
                              (255, 255, 255) if enabled else (190, 194, 210))
