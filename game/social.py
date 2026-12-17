"""Online presence for the main menu: who is online, popups ("toasts") and missed notifications.

:class:`Hub` polls the online service (``/lobby/state``, which doubles as our "I am online" heartbeat) and turns
changes into toasts: a friend coming online, a friend request, a game invite.  Friend requests and invites stay on
the server until they are answered, so anything ignored is still listed by :meth:`Hub.missed`.
:class:`PlayersPanel` draws the "Online now" list next to the main menu buttons.

The logic (``ingest``, ``advance``, ``missed``) is separate from the drawing so it can be tested without a window.
"""

from __future__ import annotations

import asyncio
import math
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Optional

import pygame

from game import display, fx, pygame_ui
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
                self.value = self.fn()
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

    def __init__(self, fetch: Optional[Callable[[], Optional[dict]]] = None, interval: float = POLL_SECONDS,
                 clock: Callable[[], float] = time.monotonic):
        self._fetch = fetch or friends_client.lobby_state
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
        views, y = [], 14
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
        pygame.draw.rect(screen, (10, 12, 20), rect.move(3, 4), border_radius=12)
        pygame_ui.draw_rounded_rect(screen, (30, 32, 46), rect, radius=12, border=2, border_color=accent)
        pygame.draw.rect(screen, accent, (rect.x + 2, rect.y + 12, 4, rect.h - 24), border_radius=2)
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
        pygame.draw.rect(screen, accent, (rect.x + 14, rect.bottom - 5, int((rect.w - 28) * left), 3), border_radius=2)


def _draw_icon(screen: pygame.Surface, kind: str, center: tuple[int, int], t_now: float) -> None:
    cx, cy = center
    accent = ACCENT[kind]
    if kind == "online":  # a pulsing green dot
        pulse = 1 + 0.25 * math.sin(t_now * 7)
        pygame.draw.circle(screen, fx.lerp_color(accent, (30, 32, 46), 0.55), (cx, cy), int(13 * pulse))
        pygame.draw.circle(screen, accent, (cx, cy), 7)
    elif kind == "request":  # person with a plus
        pygame.draw.circle(screen, accent, (cx - 3, cy - 5), 5)
        pygame.draw.ellipse(screen, accent, (cx - 11, cy + 1, 16, 10))
        pygame.draw.line(screen, (255, 255, 255), (cx + 8, cy - 4), (cx + 8, cy + 4), 2)
        pygame.draw.line(screen, (255, 255, 255), (cx + 4, cy), (cx + 12, cy), 2)
    elif kind == "invite":  # a tiny potato that bounces
        hop = abs(math.sin(t_now * 6)) * 5
        pygame.draw.ellipse(screen, (196, 150, 92), (cx - 11, cy - 8 - hop, 22, 17))
        pygame.draw.circle(screen, (60, 40, 25), (cx - 3, cy - 3 - hop), 1)
        pygame.draw.circle(screen, (60, 40, 25), (cx + 4, cy - 3 - hop), 1)
    elif kind == "missed":  # a bell
        pygame.draw.circle(screen, accent, (cx, cy - 2), 8)
        pygame.draw.rect(screen, accent, (cx - 8, cy - 2, 16, 8))
        pygame.draw.circle(screen, accent, (cx, cy + 9), 3)
    else:
        pygame.draw.circle(screen, accent, (cx, cy), 8, 2)


# ---------------------------------------------------------------------------
# The "Online now" panel
# ---------------------------------------------------------------------------
class PlayersPanel:
    """Everyone who is online, each with a button: add friend, accept, or invite to a game."""

    width = 380
    ROW_H = 52

    def __init__(self, hub: Hub):
        self.hub = hub
        self.tab = "all"
        self.scroll = 0.0
        self.elapsed = 0.0
        self.hover = fx.HoverAnim()
        self.born: dict[str, float] = {}
        self.last_count = 0
        self.pop = 0.0

    # --- data ---
    def rows(self) -> list[dict]:
        return [p for p in self.hub.players if self.tab == "all" or p.get("friend")]

    def action_for(self, p: dict) -> tuple[str, tuple, bool]:
        """(label, colors, enabled) of the button on a player's row."""
        if p.get("friend"):
            if self.hub.recently_invited(p["name"]):
                return t("social.invited"), GREY, False
            return t("social.invite"), BTN_BLUE, True
        if p.get("incoming"):
            return t("social.accept"), BTN_GREEN, True
        if p.get("requested") or p["name"] in self.hub.requested:
            return t("social.requested"), GREY, False
        return t("social.add"), BTN_PURPLE, True

    # --- layout ---
    def _tabs(self, rect: pygame.Rect) -> tuple[pygame.Rect, pygame.Rect]:
        return (pygame.Rect(rect.x + 14, rect.y + 52, 110, 28), pygame.Rect(rect.x + 132, rect.y + 52, 120, 28))

    def _list(self, rect: pygame.Rect) -> pygame.Rect:
        return pygame.Rect(rect.x + 10, rect.y + 92, rect.w - 20, rect.h - 104)

    def _button(self, row_rect: pygame.Rect) -> pygame.Rect:
        return pygame.Rect(row_rect.right - 112, row_rect.y + (row_rect.h - 30) // 2, 102, 30)

    def _sign_in_rect(self, rect: pygame.Rect) -> pygame.Rect:
        return pygame.Rect(0, 0, 170, 40).move(rect.centerx - 85, rect.centery + 30)

    def _max_scroll(self, rect: pygame.Rect) -> float:
        return max(0.0, len(self.rows()) * self.ROW_H - self._list(rect).h)

    # --- events ---
    def handle_event(self, event, rect: pygame.Rect) -> Optional[tuple]:
        if not friends_client.is_signed_in():
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and self._sign_in_rect(rect).collidepoint(event.pos):
                return ("sign_in",)
            return None
        if event.type == pygame.MOUSEWHEEL and rect.collidepoint(display.mouse_pos()):
            self.scroll = max(0.0, min(self._max_scroll(rect), self.scroll - event.y * 44))
            return (None,)
        if event.type != pygame.MOUSEBUTTONDOWN or event.button != 1 or not rect.collidepoint(event.pos):
            return None
        for name, tab_rect in zip(("all", "friends"), self._tabs(rect)):
            if tab_rect.collidepoint(event.pos) and self.tab != name:
                self.tab, self.scroll = name, 0.0
                return (None,)
        lst = self._list(rect)
        if lst.collidepoint(event.pos):
            for idx, p in enumerate(self.rows()):
                row = pygame.Rect(lst.x, lst.y + idx * self.ROW_H - int(self.scroll), lst.w, self.ROW_H - 6)
                if not self._button(row).collidepoint(event.pos):
                    continue
                label, _colors, enabled = self.action_for(p)
                if not enabled:
                    return (None,)
                if p.get("friend"):
                    return (("host_invite", p["name"]),)
                if p.get("incoming"):
                    self.hub.answer_request(p["name"], True)
                else:
                    self.hub.send_friend_request(p["name"])
                return (None,)
        return (None,)

    # --- drawing ---
    def draw(self, screen: pygame.Surface, dt: float, rect: pygame.Rect) -> None:
        self.elapsed += dt
        panel = pygame.Surface(rect.size, pygame.SRCALPHA)
        pygame_ui.draw_rounded_rect(panel, (22, 24, 36, 228), panel.get_rect(), radius=16)
        screen.blit(panel, rect)
        pygame.draw.rect(screen, (96, 120, 190), rect, width=2, border_radius=16)
        signed_in = friends_client.is_signed_in()
        rows = self.rows()

        # header: pulsing dot, title, player count that pops when it changes
        total = len(self.hub.players)
        if total != self.last_count:
            self.last_count, self.pop = total, 1.0
        self.pop = max(0.0, self.pop - dt * 3)
        pulse = 1 + 0.2 * math.sin(self.elapsed * 4)
        dot = (46, 204, 113) if signed_in else (120, 124, 140)
        pygame.draw.circle(screen, fx.lerp_color(dot, (22, 24, 36), 0.6), (rect.x + 28, rect.y + 28), int(11 * pulse))
        pygame.draw.circle(screen, dot, (rect.x + 28, rect.y + 28), 6)
        screen.blit(pygame_ui.font(26).render(t("social.online_title"), True, (240, 242, 250)), (rect.x + 48, rect.y + 13))
        if signed_in and self.hub.loaded:
            badge = pygame_ui.font(int(18 + 6 * self.pop)).render(str(total), True, (255, 255, 255))
            brect = badge.get_rect(center=(rect.right - 34, rect.y + 28))
            pygame_ui.draw_rounded_rect(screen, (60, 80, 150), brect.inflate(16, 8), radius=12)
            screen.blit(badge, brect)

        if not signed_in:
            self._draw_message(screen, rect, t("social.sign_in_prompt"))
            sign_in = self._sign_in_rect(rect)
            hot = sign_in.collidepoint(display.mouse_pos())
            pygame_ui.draw_button(screen, sign_in, t("social.sign_in"), BTN_GREEN[0], BTN_GREEN[1],
                                  self.hover.update("signin", hot, dt), 22)
            return

        friends_total = sum(1 for p in self.hub.players if p.get("friend"))
        mouse = display.mouse_pos()
        for name, tab_rect, label in (("all", self._tabs(rect)[0], t("social.tab_all", n=total)),
                                      ("friends", self._tabs(rect)[1], t("social.tab_friends", n=friends_total))):
            active = self.tab == name
            hot = tab_rect.collidepoint(mouse)
            color = (70, 100, 190) if active else ((52, 56, 78) if not hot else (64, 70, 100))
            pygame_ui.draw_rounded_rect(screen, color, tab_rect, radius=14)
            pygame_ui.blit_center(screen, pygame_ui.fit_text(label, tab_rect.w - 10, 16, (240, 240, 250)),
                                  tab_rect.center)

        lst = self._list(rect)
        if not self.hub.loaded:
            self._draw_message(screen, rect, t("social.connecting"), bounce=True)
            return
        if not rows:
            self._draw_message(screen, rect, t("social.alone") if self.tab == "all" else t("social.no_friends_online"),
                               t("social.alone2"), bounce=True)
            return
        self.scroll = max(0.0, min(self._max_scroll(rect), self.scroll))
        screen.set_clip(lst)
        for idx, p in enumerate(rows):
            self._draw_row(screen, lst, idx, p, dt, mouse)
        screen.set_clip(None)
        if self._max_scroll(rect) > 0:  # slim scrollbar
            track = pygame.Rect(rect.right - 8, lst.y, 4, lst.h)
            thumb_h = max(24, int(lst.h * lst.h / (len(rows) * self.ROW_H)))
            thumb_y = track.y + int((track.h - thumb_h) * self.scroll / self._max_scroll(rect))
            pygame.draw.rect(screen, (70, 74, 100), track, border_radius=2)
            pygame.draw.rect(screen, (140, 160, 230), (track.x, thumb_y, 4, thumb_h), border_radius=2)

    def _draw_row(self, screen: pygame.Surface, lst: pygame.Rect, idx: int, p: dict, dt: float, mouse) -> None:
        name = p["name"]
        born = self.born.setdefault(name, self.elapsed + min(idx, 8) * 0.05)
        k = fx.clamp01((self.elapsed - born) / 0.3)
        slide = int((1 - fx.ease_out_cubic(k)) * 70)
        row = pygame.Rect(lst.x + slide, lst.y + idx * self.ROW_H - int(self.scroll), lst.w, self.ROW_H - 6)
        if row.bottom < lst.top or row.top > lst.bottom:
            return
        hot = row.collidepoint(mouse)
        color = (58, 63, 90) if hot else (40, 43, 62)
        flash = 1 - (self.hub.clock() - self.hub.joined_at.get(name, -1e9)) / ARRIVAL_FLASH
        if flash > 0:
            color = fx.lerp_color(color, (50, 120, 84), fx.clamp01(flash))
        pygame_ui.draw_rounded_rect(screen, color, row, radius=10)
        friend = bool(p.get("friend"))
        if friend:
            pygame.draw.rect(screen, (46, 204, 113), (row.x, row.y + 8, 4, row.h - 16), border_radius=2)
        dot_y = row.centery
        pulse = 1 + 0.15 * math.sin(self.elapsed * 3 + idx)
        pygame.draw.circle(screen, (46, 204, 113) if friend else (110, 190, 230), (row.x + 22, dot_y), int(5 * pulse))
        sub = t("social.hosting") if p.get("hosting") else (t("social.friend") if friend else "")
        name_y = row.y + (8 if sub else 14)
        screen.blit(pygame_ui.fit_text(name, row.w - 160, 20, (245, 246, 252)), (row.x + 38, name_y))
        if sub:
            screen.blit(pygame_ui.font(14).render(sub, True, (240, 170, 90) if p.get("hosting") else (150, 210, 170)),
                        (row.x + 38, row.y + 29))
        label, colors, enabled = self.action_for(p)
        btn = self._button(row)
        hover_t = self.hover.update(name, enabled and btn.collidepoint(mouse), dt)
        pygame_ui.draw_button(screen, btn, label, colors[0], colors[1], hover_t, 16,
                              (255, 255, 255) if enabled else (190, 194, 210))

    def _draw_message(self, screen: pygame.Surface, rect: pygame.Rect, text: str, sub: str = "",
                      bounce: bool = False) -> None:
        cy = rect.centery - 30
        if bounce:  # three bouncing potato-coloured dots
            for i in range(3):
                y = cy - 44 - abs(math.sin(self.elapsed * 4 - i * 0.6)) * 10
                pygame.draw.circle(screen, (196, 150, 92), (rect.centerx - 24 + i * 24, int(y)), 7)
        words, line, lines = text.split(), "", []
        for word in words:  # wrap to the panel width
            trial = f"{line} {word}".strip()
            if pygame_ui.font(18).size(trial)[0] > rect.w - 50 and line:
                lines.append(line)
                line = word
            else:
                line = trial
        lines.append(line)
        for i, ln in enumerate(lines):
            pygame_ui.blit_center(screen, pygame_ui.font(18).render(ln, True, (215, 220, 235)), (rect.centerx, cy + i * 24))
        if sub:
            pygame_ui.blit_center(screen, pygame_ui.font(15).render(sub, True, (140, 150, 180)),
                                  (rect.centerx, cy + len(lines) * 24 + 4))
