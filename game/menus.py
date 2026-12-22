"""Menu screens: the animated overlay runner plus multiplayer, friends and chat."""

from __future__ import annotations

import asyncio
import datetime
import math
import time
from collections.abc import Callable
from typing import Optional

import pygame

from game import cloud, display, fx, gfx, loading, pygame_ui, replays, social
from game.i18n import t
from game.pygame_ui import BTN_BLUE, BTN_GOLD, BTN_GREEN, BTN_ORANGE, BTN_PURPLE, BTN_RED
from shared import friends_client, multiplayer, web
from shared.version import __version__

WHITE = (255, 255, 255)


def button(label: "str | Callable[[], str]", colors, action, badge: Optional[Callable[[], int]] = None):
    """Button definition tuple used by :func:`run_overlay`.

    ``label`` may be a function (re-evaluated every frame); ``badge`` returns a count drawn as a red bubble.
    """
    return (label, colors[0], colors[1], action) + ((badge,) if badge else ())


# ---------------------------------------------------------------------------
# Overlay runner
# ---------------------------------------------------------------------------
async def run_overlay(*args, **kwargs):
    """Blocking menu (see :func:`_run_overlay`); holding an arrow key repeats while it is open."""
    with pygame_ui.key_repeat():
        return await _run_overlay(*args, **kwargs)


async def _run_overlay(title, info_lines, button_defs, *, title_color=WHITE, on_esc=None, on_enter=None,
                per_frame: Optional[Callable] = None, background: Optional[Callable] = None,
                dim: int = 150, wave_title: bool = False, footer_left: "str | Callable" = "", footer_right: str = "",
                footer_center: "str | Callable" = "", default_focus: int = 0, scene=None, hud=None, panel: bool = True):
    """Blocking menu. Returns the first truthy value produced by a button/callback.

    Keyboard: Up/Down (or Left/Right, Tab, Home/End) move the highlighted button, Enter activates it, Escape
    runs ``on_esc``. The mouse moves the highlight too, so both inputs always agree on what Enter will do.

    ``info_lines`` may be a list or a callable returning a list (re-evaluated every frame).
    ``background(screen, dt)`` draws behind the menu (default: a frozen copy of the screen).
    ``scene`` is drawn between the background and the buttons and may add things on top of them (``.draw(screen, dt)``,
    ``.draw_top(screen, dt)``, ``.blocked`` = the button rects, set every frame); ``hud`` draws on top of everything,
    e.g. popups (``.draw(screen, dt)``). Both have ``.handle_event(event, size)`` returning ``None`` (not handled)
    or ``(result,)``. ``panel=False`` leaves out the dark box behind the buttons so the background shows.
    """
    screen = pygame_ui.get_screen()
    if background is None:
        frozen = screen.copy()

        def background(surface, _dt):
            surface.blit(frozen, (0, 0))

    clock = pygame.time.Clock()
    popin = fx.PopIn(0.15)
    hover = fx.HoverAnim()
    last_rects: list = []
    elapsed = 0.0
    focus = min(default_focus, len(button_defs) - 1) if button_defs else -1
    last_mouse = display.mouse_pos()
    w, h = screen.get_size()

    while True:
        screen = display.canvas()
        w, h = screen.get_size()
        dt = clock.get_time() / 1000
        elapsed += dt
        if per_frame:
            res = per_frame()
            if res:
                return res

        lines = info_lines() if callable(info_lines) else info_lines
        n = len(button_defs)
        header = 110 if title else 30
        info_h = len(lines) * 36 + (10 if lines else 0)
        avail = h - 40 - header - info_h - 20
        step = min(55, max(36, avail // max(1, n)))
        btn_h = min(45, step - 8)
        box_h = min(h - 20, header + info_h + n * step + 20)
        box = pygame.Rect(0, 0, 450, box_h)
        box.center = (w // 2, h // 2)

        background(screen, dt)
        if dim:
            pygame_ui.dim_overlay(screen, dim)
        if scene is not None:
            scene.draw(screen, dt)
        if panel:
            pygame_ui.draw_rounded_rect(screen, (30, 30, 40), box, radius=20, border=2, border_color=WHITE)

        title_y = box.top + 58
        if wave_title:
            fx.draw_wave_title(screen, title, (box.centerx, title_y), 40, title_color, t=elapsed)
        elif title:
            pygame_ui.blit_center(screen, pygame_ui.fit_text(title, box.w - 30, 60, title_color), (box.centerx, title_y))

        y = box.top + header
        for line in lines:
            pygame_ui.blit_center(screen, pygame_ui.fit_text(line, box.w - 30, 30), (box.centerx, y))
            y += 36
        if lines:
            y += 10

        mouse = display.mouse_pos()
        if mouse != last_mouse:  # moving the mouse onto a button focuses it
            last_mouse = mouse
            for i, r in enumerate(last_rects):
                if r.collidepoint(mouse):
                    focus = i
        rects = []
        for i, bdef in enumerate(button_defs):
            label, color, hover_color = bdef[0], bdef[1], bdef[2]
            if callable(label):
                label = label()
            off_x, alpha = fx.staggered_slide(i, elapsed)
            rect = pygame.Rect(0, 0, 320, btn_h)
            rect.midtop = (box.centerx + off_x, y)
            rects.append(rect)
            hov = hover.update(i, i == focus, dt)
            if alpha < 1:
                tmp = gfx.surface((rect.w + 12, rect.h + 12), pygame.SRCALPHA)
                pygame_ui.draw_button(tmp, pygame.Rect(6, 6, rect.w, rect.h), label, color, hover_color, hov, 24)
                tmp.set_alpha(int(255 * alpha))
                screen.blit(tmp, (rect.x - 6, rect.y - 6))
            else:
                pygame_ui.draw_button(screen, rect, label, color, hover_color, hov, 24)
                if i == focus:
                    pygame_ui.draw_focus(screen, rect, radius=12, markers=True)
                count = bdef[4]() if len(bdef) > 4 else 0
                if count:  # red bubble that pulses while something waits
                    pulse = 1 + 0.12 * math.sin(elapsed * 6)
                    bub = pygame_ui.font(int(16 * pulse)).render(str(min(count, 99)), True, WHITE)
                    brect = bub.get_rect(center=(rect.right - 6, rect.top + 4)).inflate(12, 6)
                    pygame_ui.draw_rounded_rect(screen, (231, 60, 60), brect, radius=brect.h // 2, border=2, border_color=WHITE)
                    screen.blit(bub, bub.get_rect(center=brect.center))
            y += step
        last_rects = rects

        if scene is not None:
            scene.blocked = rects
            scene.draw_top(screen, dt)
        left_text = footer_left() if callable(footer_left) else footer_left
        if left_text:
            screen.blit(pygame_ui.font(16).render(left_text, True, (230, 240, 255)), (10, h - 26))
        if footer_right:
            surf = pygame_ui.font(16).render(footer_right, True, (230, 240, 255))
            screen.blit(surf, (w - surf.get_width() - 10, h - 26))
        center_text = footer_center() if callable(footer_center) else footer_center
        if center_text:
            surf = pygame_ui.font(16).render(center_text, True, (255, 190, 170))
            screen.blit(surf, surf.get_rect(midbottom=(w // 2, h - 8)))

        if hud is not None:
            hud.draw(screen, dt)
        popin.apply(screen)
        display.present()
        clock.tick(display.FPS)
        await asyncio.sleep(0)  # let the browser draw and deliver input

        for event in display.events():
            if event.type == pygame.QUIT:
                return "exit"
            handled = hud.handle_event(event, (w, h)) if hud is not None else None
            if handled is None and scene is not None:
                handled = scene.handle_event(event, (w, h))
            if handled is not None:
                if handled[0]:
                    return handled[0]
                continue
            if event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE and on_esc:
                    res = await web.call(on_esc())
                    if res:
                        return res
                elif n and event.key in (pygame.K_DOWN, pygame.K_RIGHT, pygame.K_TAB):
                    backwards = event.key == pygame.K_TAB and event.mod & pygame.KMOD_SHIFT
                    focus = (focus + (-1 if backwards else 1)) % n
                elif n and event.key in (pygame.K_UP, pygame.K_LEFT):
                    focus = (focus - 1) % n
                elif n and event.key == pygame.K_HOME:
                    focus = 0
                elif n and event.key == pygame.K_END:
                    focus = n - 1
                elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    action = button_defs[focus][3] if 0 <= focus < n else on_enter
                    res = await web.call(action()) if action else None
                    if res:
                        return res
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                for rect, bdef in zip(rects, button_defs):
                    if rect.collidepoint(event.pos):
                        res = await web.call(bdef[3]())
                        if res:
                            return res
                        break


async def message(title: str, lines: list[str], ok_label: Optional[str] = None, error: bool = False) -> None:
    """Small blocking notice with a single OK button."""
    colors = BTN_RED if error else BTN_BLUE
    await run_overlay(title, lines, [button(ok_label or t("common.ok"), colors, lambda: "ok")],
                on_esc=lambda: "ok", on_enter=lambda: "ok")


# ---------------------------------------------------------------------------
# Account helpers
# ---------------------------------------------------------------------------
async def ensure_signed_in(app) -> bool:
    """Make sure friends/chat can be used; prompts for a login if needed."""
    if friends_client.is_signed_in():
        return True
    await message(t("account.title"), [t("account.needed")])
    username = await pygame_ui.draw_text_input(t("account.title"), t("name.label"), default=app.name, max_len=24)
    if not username:
        return False
    password = await pygame_ui.draw_text_input(t("account.title"), t("name.password"), password=True)
    if not password:
        return False
    wait = t("loading.signing_in")
    result = await loading.run(friends_client.login, username.strip(), password, message=wait)
    if result == friends_client.AUTH_UNKNOWN:
        confirm = await run_overlay(t("account.title"), [t("account.create_q", name=username.strip())], [
            button(t("account.create"), BTN_GREEN, lambda: "yes"), button(t("common.cancel"), BTN_RED, lambda: "no")],
            on_esc=lambda: "no")
        if confirm != "yes":
            return False
        result = await loading.run(friends_client.register, username.strip(), password, message=wait)
    if result != friends_client.AUTH_OK:
        await message(t("account.title"), [t("name.err_server") if result == friends_client.AUTH_ERROR else t("account.failed")],
                error=True)
        return False
    app.name = username.strip()
    if friends_client.remembered_login():
        friends_client.save_session(app.name)
    await sync_cloud(app)
    return True


async def sync_cloud(app) -> None:
    """Download the account's saved data and apply it; offer to retry while the server is unreachable."""
    while friends_client.is_signed_in() and not await loading.run(cloud.pull, message=t("loading.cloud")):
        choice = await run_overlay(t("account.title"), [t("cloud.failed"), t("cloud.failed2")], [
            button(t("cloud.retry"), BTN_GREEN, lambda: "retry"),
            button(t("cloud.offline"), BTN_RED, lambda: "offline")], on_esc=lambda: "offline")
        if choice != "retry":
            break  # offline still needs a profile, from whatever data is here
    app.load_profile()


_Poller = social.Poller


# ---------------------------------------------------------------------------
# Chat
# ---------------------------------------------------------------------------
async def show_chat_screen(app) -> None:
    if not await ensure_signed_in(app):
        return
    me = friends_client.current_user() or app.name
    friends = friends_client.list_friends()
    if not friends:
        await message(t("chat.title"), [t("chat.need_friends")])
        return

    screen = pygame_ui.get_screen()
    selected, draft = friends[0], ""
    background = screen.copy()
    clock = pygame.time.Clock()
    popin = fx.PopIn()
    poller = _Poller(friends_client.list_chat_async if web.IS_WEB else friends_client.list_chat, 2.5)
    elapsed = 0.0
    pygame.key.set_repeat(350, 55)

    box = pygame.Rect(0, 0, 760, 460)
    box.center = screen.get_rect().center
    left = pygame.Rect(box.x + 16, box.y + 56, 180, box.h - 78)
    right = pygame.Rect(box.x + 204, box.y + 56, box.w - 220, box.h - 78)
    input_rect = pygame.Rect(right.x + 12, right.bottom - 50, right.w - 110, 34)
    send_rect = pygame.Rect(right.right - 82, right.bottom - 50, 70, 34)
    back_rect = pygame.Rect(box.x + 18, box.bottom - 46, 108, 34)

    def row_rect(idx):
        return pygame.Rect(left.x + 10, left.y + 52 + idx * 40, left.w - 20, 34)

    def send():
        nonlocal draft
        if draft.strip() and friends_client.send_chat(selected, draft.strip()):
            draft = ""
            poller.value = friends_client.list_chat()

    try:
        while True:
            screen = display.canvas()
            elapsed += clock.get_time()
            mouse = display.mouse_pos()
            screen.blit(background, (0, 0))
            pygame_ui.dim_overlay(screen, 140)
            pygame_ui.draw_rounded_rect(screen, (30, 30, 45), box, radius=16, border=2, border_color=(120, 120, 255))
            pygame_ui.blit_center(screen, pygame_ui.font(38).render(t("chat.title"), True, (235, 235, 240)),
                                  (box.centerx, box.y + 30))
            pygame_ui.draw_rounded_rect(screen, (48, 50, 65), left, radius=10)
            pygame_ui.draw_rounded_rect(screen, (28, 29, 40), right, radius=10)
            screen.blit(pygame_ui.font(24).render(t("friends.title"), True, (190, 190, 215)), (left.x + 12, left.y + 10))

            for idx, friend in enumerate(friends):
                rr = row_rect(idx)
                is_sel = friend == selected
                color = (70, 76, 110) if is_sel else ((95, 110, 170) if rr.collidepoint(mouse) else (45, 47, 58))
                pygame_ui.draw_rounded_rect(screen, color, rr, radius=8)
                if is_sel:
                    gfx.rect(screen, (110, 210, 140), rr, width=2, border_radius=8)
                screen.blit(pygame_ui.font(18).render(friend, True, (245, 245, 245)), (rr.x + 12, rr.y + 7))

            lines = []
            for msg in reversed(poller.value or []):
                if msg.get("sender") == selected and msg.get("recipient") == me:
                    lines.append(f"{selected}: {msg.get('message', '')}")
                elif msg.get("sender") == me and msg.get("recipient") == selected:
                    lines.append(f"{t('chat.you')}: {msg.get('message', '')}")
            screen.blit(pygame_ui.font(24).render(selected, True, (200, 210, 225)), (right.x + 12, right.y + 12))
            y = right.y + 50
            for line in lines[-9:]:
                gfx.rect(screen, (50, 50, 70), (right.x + 12, y - 4, right.w - 24, 28), border_radius=6)
                clip = pygame.Rect(0, 0, right.w - 40, 24)
                screen.blit(pygame_ui.font(16).render(line, True, (230, 230, 235)), (right.x + 20, y), clip)
                y += 34

            pygame_ui.draw_rounded_rect(screen, (50, 50, 70), input_rect, radius=8, border=2, border_color=(110, 110, 160))
            shown = pygame_ui.font(16).render(draft, True, (250, 250, 250))
            i = 0
            while shown.get_width() > input_rect.w - 20 and i < len(draft):
                i += 1
                shown = pygame_ui.font(16).render(draft[i:], True, (250, 250, 250))
            screen.blit(shown, (input_rect.x + 10, input_rect.y + 8))
            if (int(elapsed) // 450) % 2 == 0:
                cx = input_rect.x + 12 + shown.get_width()
                gfx.line(screen, (250, 250, 250), (cx, input_rect.y + 7), (cx, input_rect.y + 27), 2)
            pygame_ui.draw_button(screen, send_rect, t("chat.send"), (50, 180, 120), (80, 220, 150),
                                  1.0 if send_rect.collidepoint(mouse) else 0.0, 14)
            pygame_ui.draw_button(screen, back_rect, t("common.back"), (180, 65, 60), (220, 90, 70),
                                  1.0 if back_rect.collidepoint(mouse) else 0.0, 14)

            popin.apply(screen)
            display.present()
            clock.tick(display.FPS)
            await asyncio.sleep(0)  # let the browser draw and deliver input

            for event in display.events():
                if event.type == pygame.QUIT or (event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE):
                    return
                if event.type == pygame.KEYDOWN:
                    if event.key in (pygame.K_UP, pygame.K_DOWN) and friends:
                        step_dir = -1 if event.key == pygame.K_UP else 1
                        selected = friends[(friends.index(selected) + step_dir) % len(friends)]
                        draft = ""
                    elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                        send()
                    elif event.key == pygame.K_BACKSPACE:
                        draft = draft[:-1]
                    elif event.unicode and event.unicode.isprintable() and len(draft) < 500:
                        draft += event.unicode
                elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    clicked = next((f for idx, f in enumerate(friends) if row_rect(idx).collidepoint(event.pos)), None)
                    if clicked:
                        selected, draft = clicked, ""
                    elif web.IS_WEB and input_rect.collidepoint(event.pos):
                        typed = await web.prompt(t("chat.title"), draft, False, 500,
                                                 t("chat.send"), t("common.cancel"))
                        if typed is not None:
                            draft = typed
                            send()
                    elif send_rect.collidepoint(event.pos):
                        send()
                    elif back_rect.collidepoint(event.pos):
                        return
    finally:
        pygame.key.set_repeat()
        poller.stop()


# ---------------------------------------------------------------------------
# Friends
# ---------------------------------------------------------------------------
async def show_friends_menu() -> Optional[str]:
    return await run_overlay(t("friends.title"), [t("friends.subtitle")], [
        button(t("friends.view"), BTN_BLUE, lambda: "view"),
        button(t("friends.inbox"), BTN_GOLD, lambda: "inbox"),
        button(t("friends.hosts"), BTN_GREEN, lambda: "hosts"),
        button(t("friends.add"), BTN_PURPLE, lambda: "add"),
        button(t("common.back"), BTN_RED, lambda: "back"),
    ], on_esc=lambda: "back")


async def show_friend_list() -> None:
    friends = friends_client.list_friends()
    if not friends:
        await message(t("friends.title"), [t("friends.none")])
        return
    await pygame_ui.draw_scrollable_list(t("friends.title"), [(f,) for f in friends], [(t("friends.col_friend"), 1.0)],
                                   close_label=t("common.back"))


async def show_add_friend() -> None:
    target = await pygame_ui.draw_text_input(t("friends.add"), t("friends.add_prompt"), max_len=24)
    if not target:
        return
    ok = friends_client.send_friend_request(target.strip())
    await message(t("friends.request_title"), [t("friends.sent", name=target) if ok else t("friends.send_failed")], error=not ok)


async def show_friend_inbox() -> None:
    pending = friends_client.list_pending_requests()
    if not pending:
        await message(t("friends.inbox"), [t("friends.no_pending")])
        return
    rows = [(p.get("requester"), p.get("message") or "") for p in pending]
    sel = await pygame_ui.draw_scrollable_list(
        t("friends.inbox"), rows, [(t("friends.col_requester"), 0.4), (t("friends.col_message"), 0.6)],
        action_buttons_per_row=[
            {"label": t("friends.accept"), "color": (46, 204, 113), "hover": (39, 174, 96), "value": "accept"},
            {"label": t("friends.reject"), "color": (231, 76, 60), "hover": (192, 57, 43), "value": "reject"}],
        close_label=t("common.back"))
    if sel is None:
        return
    row_idx, action = sel
    requester = rows[row_idx][0]
    ok = (friends_client.accept_friend(requester) if action == "accept"
          else friends_client.reject_friend_request(requester))
    key = ("friends.accepted" if action == "accept" else "friends.rejected") if ok else "friends.action_failed"
    await message(t("friends.inbox"), [t(key, name=requester)], error=not ok)


async def show_friend_hosts() -> Optional[tuple[str, str]]:
    """Pick a friend's lobby: returns ``("join" | "watch", session_id)``."""
    hosts = friends_client.list_friend_hosts()
    if not hosts:
        await message(t("friends.hosts_title"), [t("friends.no_hosts")])
        return None
    rows = [(h.get("host_name") or "", h.get("owner") or "", h.get("description") or "") for h in hosts]
    sel = await pygame_ui.draw_scrollable_list(
        t("friends.hosts_title"), rows,
        [(t("friends.col_host"), 0.4), (t("friends.col_owner"), 0.25), (t("friends.col_desc"), 0.35)],
        action_buttons_per_row=[{"label": t("friends.connect"), "color": (46, 204, 113), "hover": (39, 174, 96),
                                 "value": "connect"},
                                {"label": t("mp.watch"), "color": (52, 152, 219), "hover": (41, 128, 185),
                                 "value": "watch"}],
        close_label=t("common.back"))
    if sel and sel[0] != "footer" and hosts[sel[0]].get("session_id"):
        return ("watch" if sel[1] == "watch" else "join"), hosts[sel[0]]["session_id"]
    return None


# ---------------------------------------------------------------------------
# Multiplayer
# ---------------------------------------------------------------------------
async def show_players(client: multiplayer.GameClient) -> None:
    """Everyone in the lobby with their state; the host gets a Kick button on every other row."""
    while True:
        roster = client.roster()
        rows = []
        for r in roster:
            name = r["name"] + (f" {t('lobby.you')}" if r["is_you"] else "") + (f" [{t('mp.host_tag')}]" if r.get("is_admin") else "")
            rows.append((name, t(f"mp.state_{r['state']}"), str(r.get("score", 0))))
        kick = [{"label": t("mp.kick"), "color": (231, 76, 60), "hover": (192, 57, 43), "value": "kick"}] \
            if client.is_admin else None
        sel = await pygame_ui.draw_scrollable_list(
            t("lobby.players", count=len(rows)), rows,
            [(t("mp.col_player"), 0.5), (t("mp.col_state"), 0.3), (t("mp.col_score"), 0.2)],
            action_buttons_per_row=kick, close_label=t("common.back"))
        if not sel or sel[0] == "footer":
            return
        row_idx, _action = sel
        if not roster[row_idx]["is_you"]:
            client.admin_kick(roster[row_idx]["id"])
            await asyncio.sleep(0.25)  # let the server's next state update drop them from the list


async def play_menu(app, background: Optional[Callable] = None) -> Optional[str]:
    """Pick what to play: returns ``"start"`` (classic), ``"daily"``, ``"oil"``, or ``None`` for back."""
    res = await run_overlay(
        t("menu.play"), lambda: [daily_reset_text()],
        [button(t("menu.classic"), BTN_GREEN, lambda: "start"),
         button(t("menu.daily"), BTN_ORANGE, lambda: "daily"),
         button(t("menu.oil"), BTN_ORANGE, lambda: "oil"),
         button(t("common.back"), BTN_RED, lambda: "back")],
        background=background, dim=30 if background else 150, on_esc=lambda: "back", on_enter=lambda: "start")
    return None if res in (None, "back") else res


async def show_invite_friends(app) -> None:
    """Friends who are online, each with an Invite button for the lobby we are hosting."""
    hub = app.social
    while True:
        hub.tick()
        friends = hub.friends_online()
        if not friends:
            await message(t("lobby.invite"), [t("social.no_friends_online")])
            return
        rows = [(p["name"], t("social.invited") if hub.recently_invited(p["name"]) else "") for p in friends]
        sel = await pygame_ui.draw_scrollable_list(
            t("lobby.invite"), rows, [(t("friends.col_friend"), 0.6), (t("mp.col_state"), 0.4)],
            action_buttons_per_row=[{"label": t("social.invite"), "color": (52, 152, 219), "hover": (41, 128, 185),
                                     "value": "invite"}], close_label=t("common.back"))
        if not sel or sel[0] == "footer":
            return
        name = friends[sel[0]]["name"]
        if friends_client.send_game_invite(name):
            hub.mark_invited(name)
            hub.info(t("social.toast_invite_sent", name=name))
        else:
            hub.info(t("social.toast_invite_failed", name=name))


async def show_online_players(app) -> Optional[tuple]:
    """Keyboard-friendly twin of the main menu panel. Returns ``("host_invite", name)`` to host and invite."""
    if not await ensure_signed_in(app):
        return None
    hub = app.social
    while True:
        hub.tick()
        players = hub.players
        if not players:
            await message(t("social.players_title"), [t("social.alone"), t("social.alone2")])
            return None
        rows = [(p["name"], t("social.playing") if p.get("playing")
                 else t("social.status_friend") if p.get("friend") else t("social.status_stranger")) for p in players]
        sel = await pygame_ui.draw_scrollable_list(
            t("social.players_title"), rows, [(t("mp.col_player"), 0.6), (t("mp.col_state"), 0.4)],
            action_buttons_per_row=[
                {"label": t("social.add"), "color": (155, 89, 182), "hover": (142, 68, 173), "value": "add"},
                {"label": t("social.invite"), "color": (52, 152, 219), "hover": (41, 128, 185), "value": "invite"},
                {"label": t("mp.watch"), "color": (230, 126, 34), "hover": (211, 84, 0), "value": "watch"}],
            close_label=t("common.back"))
        if not sel or sel[0] == "footer":
            return None
        player, action = players[sel[0]], sel[1]
        name = player["name"]
        if action == "watch":
            if player.get("session"):
                return ("spectate", player["session"])
            if player.get("playing"):
                return ("watch_live", name)
            await message(t("mp.watch"), [t("mp.not_hosting", name=name)])
        elif action == "add":
            if player.get("friend"):
                await message(t("friends.request_title"), [t("social.already_friends", name=name)])
            elif player.get("incoming"):
                hub.answer_request(name, True)
            elif name in hub.requested or player.get("requested"):
                await message(t("friends.request_title"), [t("social.requested")])
            else:
                hub.send_friend_request(name)
        elif player.get("friend"):
            return ("host_invite", name)
        else:
            await message(t("social.invite"), [t("social.only_friends", name=name)])


async def show_notifications(app) -> Optional[tuple]:
    """Every friend request and game invite nobody answered yet, with accept/deny buttons."""
    hub = app.social
    while True:
        hub.tick()
        items = hub.missed()
        if not items:
            await message(t("social.notifications_title"), [t("social.none_missed")])
            return None
        rows = [(t("social.kind_invite") if i["kind"] == "invite" else t("social.kind_request"), i["name"]) for i in items]
        sel = await pygame_ui.draw_scrollable_list(
            t("social.notifications_title"), rows, [(t("social.col_kind"), 0.5), (t("social.col_from"), 0.5)],
            action_buttons_per_row=[
                {"label": t("social.accept"), "color": (46, 204, 113), "hover": (39, 174, 96), "value": "accept"},
                {"label": t("social.deny"), "color": (231, 76, 60), "hover": (192, 57, 43), "value": "deny"}],
            close_label=t("common.back"))
        if not sel or sel[0] == "footer":
            return None
        item, accept = items[sel[0]], sel[1] == "accept"
        if item["kind"] == "request":
            hub.answer_request(item["name"], accept)
        elif accept:
            session_id = hub.accept_invite(item["id"])
            if session_id:
                return ("invite_join", session_id)
            await message(t("social.kind_invite"), [t("social.toast_game_ended")], error=True)
        else:
            hub.decline_invite(item["id"])


async def host_and_invite(app, name: str) -> Optional[str]:
    """Open a lobby right away, invite ``name`` and wait in it. Returns ``"start"`` when a game begins."""
    host = multiplayer.SessionHost(app.name)
    if not host.start(owner=app.name, host_name=f"{app.name}'s host", public=False):  # for that friend only
        await message(t("mp.title"), [t("mp.host_failed")], error=True)
        return None
    app.mp_host = host
    if friends_client.send_game_invite(name):
        app.social.mark_invited(name)
        app.social.info(t("social.toast_invite_sent", name=name))
    else:
        await message(t("mp.title"), [t("social.toast_invite_failed", name=name)], error=True)
    if await _join(app, host.session_id, host.admin_key) == "start":
        return "start"
    app.leave_multiplayer()
    return None


async def show_lobby_screen(app, client: multiplayer.GameClient, is_admin: bool):
    def on_start():
        if is_admin:
            client.admin_start()

    async def on_players():
        await show_players(client)

    def leave():
        app.leave_multiplayer()
        return "back"

    async def on_invite():
        await show_invite_friends(app)

    async def on_copy_link():
        link = await loading.run(friends_client.invite_link, client.session_id, message=t("loading.connecting"))
        text = link or client.session_id  # no web version to point to: the code still works with "Join with Code"
        if replays.copy_to_clipboard(text):
            app.social.info(t("lobby.link_copied" if link else "lobby.code_copied"))
        else:
            app.social.info(t("lobby.copy_failed"))

    def lobby_callback():
        app.social.tick()
        if client.should_start_game:
            client.should_start_game = False
            return "start"
        if client.connection_error or client.was_kicked:
            app.leave_multiplayer()
            return "kicked"
        return None

    def info():
        names = [f"{client.name} {t('lobby.you')}"] + [p["name"] for p in client.remote_players.values()]
        app.discord.update(t("presence.lobby"), t("presence.players", count=len(names)), join_secret=client.session_id)
        lines = [t("lobby.players", count=len(names))] + names[:5]
        lines.insert(0, t("lobby.mode", mode=t("mode.RisingOil" if client.mode == "oil" else "mode.Flappy")))
        if client.client_id and client.server_protocol < 3:
            lines.append(t("mp.old_server"))
        return lines

    buttons = []
    if is_admin:
        buttons.append(button(t("lobby.start"), BTN_GREEN, on_start))
        buttons.append(button(t("lobby.mode_btn"), BTN_PURPLE,
                              lambda: client.admin_mode("classic" if client.mode == "oil" else "oil")))
    buttons.append(button(t("lobby.players_btn"), BTN_BLUE, on_players))
    if is_admin:
        buttons.append(button(lambda: t("lobby.open" if client.public else "lobby.private"), BTN_ORANGE,
                              lambda: client.admin_public(not client.public)))
    buttons.append(button(t("lobby.copy_link"), BTN_GOLD, on_copy_link))
    if is_admin and friends_client.is_signed_in():
        buttons.append(button(t("lobby.invite"), BTN_GOLD, on_invite))
    buttons.append(button(t("lobby.disconnect"), BTN_RED, leave))
    return await run_overlay(t("lobby.title"), info, buttons, on_esc=leave, per_frame=lobby_callback, hud=app.social)


async def _join(app, session_id: str, admin_key: Optional[str] = None):
    client = multiplayer.GameClient(session_id, app.name, admin_key)
    client.skin_png = app.potato_png  # the others see our potato, not their own
    if await loading.run(client.connect, message=t("loading.connecting")):
        app.mp_client = client
        return await show_lobby_screen(app, client, bool(admin_key))
    await message(t("mp.title"), [t("mp.connect_failed"), client.last_error[:60]] if client.last_error else [t("mp.connect_failed")], error=True)
    return None


async def watch_session(app, session_id: str) -> Optional[str]:
    """Watch a lobby without joining it. Returns ``"start"`` once connected (the game screen shows the round)."""
    client = multiplayer.GameClient(session_id, app.name, spectator=True)
    if await loading.run(client.connect, message=t("loading.connecting")):
        backdrop, began = display.canvas().copy(), time.monotonic()
        while not client.connection_error and not client.client_id and time.monotonic() - began < 8:
            for event in display.events():
                if event.type == pygame.QUIT or (event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE):
                    client.disconnect()
                    return None
            loading.draw(backdrop, t("loading.connecting"), time.monotonic() - began)
            display.present()
            await asyncio.sleep(1 / 30)
        if client.client_id and not client.connection_error:
            client.should_start_game = False  # that flag means "a new round began" once we are watching
            app.mp_client = client
            return "start"
        client.disconnect()
    lines = [t("mp.watch_failed")] + ([client.last_error[:60]] if client.last_error else [])
    await message(t("mp.title"), lines, error=True)
    return None


def _lobby_rows(lobbies: list[dict]) -> list[tuple]:
    return [(str(lb.get("host") or "?"), f"{lb.get('players', 0)}/{lb.get('max_players', 16)}",
             t("mode.RisingOil" if lb.get("mode") == "oil" else "mode.Flappy"),
             t("mp.status_round" if lb.get("in_progress") else "mp.status_waiting")) for lb in lobbies]


async def show_open_lobbies(app) -> Optional[str]:
    """Public lobbies anyone can join, without waiting for friends. Returns the chosen lobby's id."""
    while True:
        lobbies = await loading.run(friends_client.list_open_lobbies, message=t("loading.connecting"))
        if not lobbies:
            await message(t("mp.open_title"), [t("mp.no_open"), t("mp.no_open2")])
            return None
        sel = await pygame_ui.draw_scrollable_list(
            t("mp.open_title"), _lobby_rows(lobbies),
            [(t("mp.col_host"), 0.3), (t("mp.col_players"), 0.15), (t("mp.col_mode"), 0.25), (t("mp.col_status"), 0.3)],
            action_buttons_per_row=[{"label": t("mp.join"), "color": (46, 204, 113), "hover": (39, 174, 96), "value": "join"}],
            close_label=t("common.back"))
        if not sel or sel[0] == "footer":
            return None
        return lobbies[sel[0]]["session_id"]


async def quick_play(app) -> Optional[str]:
    """Join the best open lobby: one still waiting for a round first, then the fullest. Returns ``"start"`` or ``None``."""
    lobbies = await loading.run(friends_client.list_open_lobbies, message=t("loading.connecting"))
    if not lobbies:
        await message(t("mp.quick_play"), [t("mp.no_open"), t("mp.no_open2")])
        return None
    best = min(lobbies, key=lambda lb: (bool(lb.get("in_progress")), -int(lb.get("players", 0))))
    return await _join(app, best["session_id"])


async def join_session(app, session_id: str):
    """Join someone else's lobby (also used for Discord invites)."""
    return await _join(app, session_id)


async def handle_multiplayer(app) -> Optional[str]:
    """Multiplayer hub. Returns ``"start"`` when a game should begin, else ``None``."""
    app.discord.update(t("presence.mp"), t("presence.browsing"))
    while True:
        choice = await run_overlay(t("mp.title"), [t("mp.subtitle")], [
            button(t("mp.quick_play"), BTN_GREEN, lambda: "quick"),
            button(t("mp.open_lobbies"), BTN_GREEN, lambda: "open"),
            button(t("mp.host"), BTN_BLUE, lambda: "create"),
            button(t("mp.join_code"), BTN_ORANGE, lambda: "code"),
            button(t("mp.chat"), BTN_PURPLE, lambda: "chat"),
            button(t("mp.friends"), BTN_PURPLE, lambda: "friends"),
            button(t("common.back"), BTN_RED, lambda: "back"),
        ], on_esc=lambda: "back")
        if choice in ("back", "kicked", "exit", None):
            return None
        if choice == "chat":
            await show_chat_screen(app)
        elif choice == "quick":
            if await quick_play(app) == "start":
                return "start"
            app.leave_multiplayer()
        elif choice == "open":
            session_id = await show_open_lobbies(app)
            if session_id and await _join(app, session_id) == "start":
                return "start"
        elif choice == "create":
            host = multiplayer.SessionHost(app.name)
            if not host.start(owner=app.name, host_name=f"{app.name}'s host"):
                await message(t("mp.title"), [t("mp.host_failed")], error=True)
                continue
            app.mp_host = host
            if await _join(app, host.session_id, host.admin_key) == "start":
                return "start"
            app.leave_multiplayer()
        elif choice == "code":
            code = await pygame_ui.draw_text_input(t("mp.join_code"), t("mp.code_prompt"), max_len=200)
            code = friends_client.parse_join_code(code or "")  # a pasted invite link works too
            if code and await _join(app, code) == "start":
                return "start"
        elif choice == "friends" and await ensure_signed_in(app):
            while True:
                sub = await show_friends_menu()
                if sub in (None, "back", "exit"):
                    break
                if sub == "view":
                    await show_friend_list()
                elif sub == "inbox":
                    await show_friend_inbox()
                elif sub == "add":
                    await show_add_friend()
                elif sub == "hosts":
                    picked = await show_friend_hosts()
                    if picked and picked[0] == "watch":
                        if await watch_session(app, picked[1]) == "start":
                            return "start"
                    elif picked and await _join(app, picked[1]) == "start":
                        return "start"


def daily_reset_text() -> str:
    """Text like ``Daily resets in 3h 12m``: the daily challenge changes at midnight UTC."""
    now = datetime.datetime.now(datetime.UTC)
    left = (now.replace(hour=0, minute=0, second=0, microsecond=0) + datetime.timedelta(days=1) - now).seconds // 60
    return t("menu.daily_in", time=f"{left // 60}h {left % 60:02d}m")


def main_menu_footer(app) -> tuple[str, str]:
    left = f"v{__version__}  •  {daily_reset_text()}"
    right = app.name + (" (Online)" if friends_client.is_signed_in() else "")
    return left, right



async def get_desktop_app() -> None:
    """Browser only: list the downloads of the latest release."""
    keys = ("title", "loading", "failed", "all", "recommended", "close")
    await web.show_release({key: t(f"app.{key}") for key in keys})
