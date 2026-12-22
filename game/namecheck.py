"""Name entry screen with an optional online account (sign in / sign up)."""

import asyncio
import sys

import pygame

from game import display, fx, gfx, loading, pygame_ui, settings
from game.i18n import t
from shared import friends_client, web

MAX_PASS_LEN = 64
TEXT_FIELDS = ("name", "password")


def _forget(online: bool) -> None:
    """"Remember me" was left unchecked: drop what this device had, keeping a fresh sign-in in memory."""
    if online:
        token, user = friends_client._token, friends_client._username
        friends_client.forget_login()
        friends_client.set_session(user, token)
    else:
        friends_client.forget_login()


def _quit():
    if web.IS_WEB:  # a web page can't close itself
        return
    pygame.quit()
    sys.exit()


def _auth_error(code: str) -> str:
    return t({
        friends_client.AUTH_BAD_PASSWORD: "name.err_password",
        friends_client.AUTH_RATE_LIMITED: "name.err_rate",
        friends_client.AUTH_EXISTS: "name.err_exists",
        friends_client.AUTH_INVALID: "name.err_invalid",
    }.get(code, "name.err_server"))


async def getname() -> str:
    """Blocking name screen; returns the chosen name (and may sign in).

    Keyboard: Tab / Up / Down move between the fields, checkboxes and buttons (Shift+Tab goes back),
    Left/Right switch between Save and Exit, Space toggles a checkbox, Enter confirms.
    """
    if not pygame.get_init():
        pygame.init()
    with pygame_ui.key_repeat():
        return await _getname()


async def _getname() -> str:
    screen = display.canvas()

    text = ""
    password = ""
    remember = False
    online = False
    focus = "name"
    error = ""
    confirm_create = False
    elapsed = 0.0
    clock = pygame.time.Clock()
    popin = fx.PopIn()
    draw = pygame_ui.draw_rounded_rect

    def order() -> list[str]:
        return ["name", *(["password"] if online else []), "online", "remember", "save", "exit"]

    def move(step: int) -> None:
        nonlocal focus
        items = order()
        focus = items[(items.index(focus) + step) % len(items)] if focus in items else "name"

    def toggle(which: str) -> None:
        nonlocal online, remember, password, error, confirm_create, focus
        if which == "online":
            online = not online
            password, error, confirm_create = "", "", False
            focus = "password" if online else "name"
        else:
            remember = not remember

    async def submit() -> str | None:
        nonlocal error, confirm_create
        name = text.strip() or "Unnamed"
        if online:
            if not password:
                error = t("name.err_need_password")
                return None
            wait = t("loading.signing_in")
            if confirm_create:
                result = await loading.run(friends_client.register, name, password, message=wait)
            else:
                result = await loading.run(friends_client.login, name, password, message=wait)
                if result == friends_client.AUTH_UNKNOWN:
                    confirm_create = True
                    error = t("name.confirm_create")
                    return None
            if result != friends_client.AUTH_OK:
                confirm_create = False
                error = _auth_error(result)
                return None
        if remember:
            friends_client.save_session(name)
        else:
            _forget(online)
        settings.set_value("name", name)
        settings.set_value("remember_name", remember)
        return name

    while True:
        screen = display.canvas()
        elapsed += clock.get_time()
        sw, sh = screen.get_size()
        box = pygame.Rect(0, 0, min(560, sw - 40), 440 if online else 390)
        box.center = (sw // 2, sh // 2)
        screen.fill((20, 20, 35))
        draw(screen, (30, 30, 48), box, radius=18, border=2, border_color=(100, 100, 180))
        pygame_ui.blit_center(screen, pygame_ui.font(36).render(t("name.title"), True, (255, 255, 255)),
                              (box.centerx, box.y + 42))

        screen.blit(pygame_ui.font(22).render(t("name.label"), True, (190, 190, 215)), (box.x + 24, box.y + 84))
        name_rect = pygame.Rect(box.x + 24, box.y + 116, box.w - 48, 44)
        pass_rect = pygame.Rect(box.x + 24, box.y + 210, box.w - 48, 44)
        y = box.y + 180
        if online:
            screen.blit(pygame_ui.font(22).render(t("name.password"), True, (190, 190, 215)), (box.x + 24, box.y + 176))
            y = box.y + 270

        def field_box(rect, value, name, masked=False, now=elapsed, surface=screen, active_name=focus):
            active = active_name == name
            draw(surface, (50, 50, 72), rect, radius=8, border=2, border_color=(170, 170, 255) if active else (110, 110, 170))
            shown = "*" * len(value) if masked else value
            surf = pygame_ui.font(26).render(shown, True, (255, 255, 255))
            i = 0
            while surf.get_width() > rect.w - 20 and i < len(shown):
                i += 1
                surf = pygame_ui.font(26).render(shown[i:], True, (255, 255, 255))
            surface.blit(surf, (rect.x + 10, rect.y + (rect.h - surf.get_height()) // 2))
            if active and (int(now) // 500) % 2 == 0:
                cx = rect.x + 11 + surf.get_width()
                gfx.line(surface, (255, 255, 255), (cx, rect.y + 6), (cx, rect.bottom - 6), 2)
            if active:
                pygame_ui.draw_focus(surface, rect, radius=10)

        field_box(name_rect, text, "name")
        if online:
            field_box(pass_rect, password, "password", masked=True)

        def checkbox(rect, label, checked, name, surface=screen, active_name=focus):
            draw(surface, (55, 55, 80), rect, radius=5, border=2, border_color=(180, 180, 200))
            if checked:
                gfx.rect(surface, (100, 220, 130), rect.inflate(-6, -6), border_radius=3)
            lbl = pygame_ui.font(16).render(label, True, (255, 255, 255) if active_name == name else (210, 210, 220))
            surface.blit(lbl, (rect.right + 10, rect.y + (rect.h - lbl.get_height()) // 2))
            if active_name == name:
                pygame_ui.draw_focus(surface, pygame.Rect(rect.x, rect.y, rect.w + 14 + lbl.get_width(), rect.h), radius=8)

        online_rect = pygame.Rect(box.x + 24, y, 22, 22)
        remember_rect = pygame.Rect(box.x + 24, y + 34, 22, 22)
        checkbox(online_rect, t("name.online"), online, "online")
        checkbox(remember_rect, t("name.remember"), remember, "remember")

        if not online and not error:
            screen.blit(pygame_ui.font(14).render(t("name.guest_note_app" if web.is_app() else "name.guest_note"), True, (255, 205, 130)), (box.x + 24, y + 66))
        if error:
            screen.blit(pygame_ui.font(16).render(error, True, (255, 150, 130)), (box.x + 24, y + 66))

        bw = (box.w - 56) // 2
        save_rect = pygame.Rect(box.x + 24, box.bottom - 92, bw, 38)
        exit_rect = pygame.Rect(save_rect.right + 8, box.bottom - 92, bw, 38)
        if web.IS_WEB:
            save_rect.w, exit_rect.size = box.w - 48, (0, 0)
        pygame_ui.draw_button(screen, save_rect, t("name.save"), (36, 140, 70), (46, 180, 100),
                              1.0 if focus == "save" else 0.0, 22)
        if not web.IS_WEB:
            pygame_ui.draw_button(screen, exit_rect, t("name.exit"), (160, 40, 40), (200, 60, 50),
                                  1.0 if focus == "exit" else 0.0, 22)
        if focus in ("save", "exit"):
            pygame_ui.draw_focus(screen, save_rect if focus == "save" else exit_rect, radius=10)
        pygame_ui.blit_center(screen, pygame_ui.font(16).render(t("name.hint"), True, (130, 130, 150)),
                              (box.centerx, box.bottom - 30))

        popin.apply(screen)
        display.present()
        clock.tick(display.FPS)
        await asyncio.sleep(0)  # let the browser draw and deliver input

        for event in display.events():
            if event.type == pygame.QUIT:
                _quit()
            if event.type == pygame.KEYDOWN:
                key = event.key
                if key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    if focus in ("online", "remember"):
                        toggle(focus)
                    elif focus == "exit":
                        _quit()
                    else:
                        result = await submit()
                        if result:
                            return result
                elif key == pygame.K_ESCAPE:
                    _quit()
                elif key in (pygame.K_TAB, pygame.K_DOWN, pygame.K_UP):
                    backwards = key == pygame.K_UP or (key == pygame.K_TAB and event.mod & pygame.KMOD_SHIFT)
                    move(-1 if backwards else 1)
                elif key in (pygame.K_LEFT, pygame.K_RIGHT) and focus in ("save", "exit"):
                    focus = "exit" if focus == "save" else "save"
                elif key == pygame.K_SPACE and focus in ("online", "remember"):
                    toggle(focus)
                elif focus in TEXT_FIELDS:
                    if key == pygame.K_BACKSPACE:
                        if focus == "password":
                            password = password[:-1]
                        else:
                            text = text[:-1]
                        confirm_create = False
                    elif event.unicode and event.unicode.isprintable():
                        confirm_create = False
                        if focus == "password" and len(password) < MAX_PASS_LEN:
                            password += event.unicode
                        elif focus == "name" and len(text) < settings.MAX_NAME_LEN:
                            text += event.unicode
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                if online_rect.collidepoint(event.pos):
                    toggle("online")
                elif remember_rect.collidepoint(event.pos):
                    toggle("remember")
                    focus = "remember"
                elif online and pass_rect.collidepoint(event.pos):
                    focus = "password"
                    if web.IS_WEB:
                        typed = await web.prompt(t("name.password"), password, True, MAX_PASS_LEN,
                                                 t("common.ok"), t("common.cancel"))
                        password, confirm_create = password if typed is None else typed, False
                elif name_rect.collidepoint(event.pos):
                    focus = "name"
                    if web.IS_WEB:
                        typed = await web.prompt(t("name.label"), text, False, settings.MAX_NAME_LEN,
                                                 t("common.ok"), t("common.cancel"))
                        text, confirm_create = text if typed is None else typed, False
                elif save_rect.collidepoint(event.pos):
                    result = await submit()
                    if result:
                        return result
                elif exit_rect.collidepoint(event.pos):
                    _quit()
