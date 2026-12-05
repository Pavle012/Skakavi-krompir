"""Name entry screen with an optional online account (sign in / sign up)."""

import sys

import pygame

from game import fx, pygame_ui, settings
from game.i18n import t
from shared import friends_client

MAX_PASS_LEN = 64


def _quit():
    pygame.quit()
    sys.exit()


def _auth_error(code: str) -> str:
    return t({
        friends_client.AUTH_BAD_PASSWORD: "name.err_password",
        friends_client.AUTH_RATE_LIMITED: "name.err_rate",
        friends_client.AUTH_EXISTS: "name.err_exists",
        friends_client.AUTH_INVALID: "name.err_invalid",
    }.get(code, "name.err_server"))


def getname() -> str:
    """Blocking name screen; returns the chosen name (and may sign in)."""
    if not pygame.get_init():
        pygame.init()
    screen = pygame.display.get_surface()
    if screen is None:
        screen = pygame.display.set_mode((800, 600), pygame.SCALED | pygame.RESIZABLE)

    text = ""
    password = ""
    remember = False
    online = False
    field = "name"
    error = ""
    confirm_create = False
    elapsed = 0.0
    clock = pygame.time.Clock()
    popin = fx.PopIn()
    draw = pygame_ui.draw_rounded_rect

    def submit() -> str | None:
        nonlocal error, confirm_create
        name = text.strip() or "Unnamed"
        if online:
            if not password:
                error = t("name.err_need_password")
                return None
            if confirm_create:
                result = friends_client.register(name, password)
            else:
                result = friends_client.login(name, password)
                if result == friends_client.AUTH_UNKNOWN:
                    confirm_create = True
                    error = t("name.confirm_create")
                    return None
            if result != friends_client.AUTH_OK:
                confirm_create = False
                error = _auth_error(result)
                return None
            if remember:
                friends_client.save_session()
        settings.set_value("name", name)
        settings.set_value("remember_name", remember)
        return name

    while True:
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

        def field_box(rect, value, active, masked=False, now=elapsed):
            draw(screen, (50, 50, 72), rect, radius=8, border=2, border_color=(170, 170, 255) if active else (130, 130, 210))
            shown = "*" * len(value) if masked else value
            surf = pygame_ui.font(26).render(shown, True, (255, 255, 255))
            i = 0
            while surf.get_width() > rect.w - 20 and i < len(shown):
                i += 1
                surf = pygame_ui.font(26).render(shown[i:], True, (255, 255, 255))
            screen.blit(surf, (rect.x + 10, rect.y + (rect.h - surf.get_height()) // 2))
            if active and (int(now) // 500) % 2 == 0:
                cx = rect.x + 11 + surf.get_width()
                pygame.draw.line(screen, (255, 255, 255), (cx, rect.y + 6), (cx, rect.bottom - 6), 2)

        field_box(name_rect, text, field == "name")
        if online:
            field_box(pass_rect, password, field == "password", masked=True)

        def checkbox(rect, label, checked):
            draw(screen, (55, 55, 80), rect, radius=5, border=2, border_color=(180, 180, 200))
            if checked:
                pygame.draw.rect(screen, (100, 220, 130), rect.inflate(-6, -6), border_radius=3)
            lbl = pygame_ui.font(16).render(label, True, (210, 210, 220))
            screen.blit(lbl, (rect.right + 10, rect.y + (rect.h - lbl.get_height()) // 2))

        online_rect = pygame.Rect(box.x + 24, y, 22, 22)
        remember_rect = pygame.Rect(box.x + 24, y + 34, 22, 22)
        checkbox(online_rect, t("name.online"), online)
        checkbox(remember_rect, t("name.remember"), remember)

        if error:
            screen.blit(pygame_ui.font(16).render(error, True, (255, 150, 130)), (box.x + 24, y + 66))

        bw = (box.w - 56) // 2
        save_rect = pygame.Rect(box.x + 24, box.bottom - 92, bw, 38)
        exit_rect = pygame.Rect(save_rect.right + 8, box.bottom - 92, bw, 38)
        mouse = pygame.mouse.get_pos()
        pygame_ui.draw_button(screen, save_rect, t("name.save"), (36, 140, 70), (46, 180, 100),
                              1.0 if save_rect.collidepoint(mouse) else 0.0, 22)
        pygame_ui.draw_button(screen, exit_rect, t("name.exit"), (160, 40, 40), (200, 60, 50),
                              1.0 if exit_rect.collidepoint(mouse) else 0.0, 22)
        pygame_ui.blit_center(screen, pygame_ui.font(16).render(t("name.hint"), True, (130, 130, 150)),
                              (box.centerx, box.bottom - 30))

        popin.apply(screen)
        pygame.display.flip()
        clock.tick(60)

        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                _quit()
            if event.type == pygame.KEYDOWN:
                if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    result = submit()
                    if result:
                        return result
                elif event.key == pygame.K_ESCAPE:
                    _quit()
                elif event.key == pygame.K_TAB and online:
                    field = "password" if field == "name" else "name"
                elif event.key == pygame.K_BACKSPACE:
                    if field == "password" and online:
                        password = password[:-1]
                    else:
                        text = text[:-1]
                    confirm_create = False
                elif event.unicode and event.unicode.isprintable():
                    confirm_create = False
                    if field == "password" and online and len(password) < MAX_PASS_LEN:
                        password += event.unicode
                    elif field == "name" and len(text) < settings.MAX_NAME_LEN:
                        text += event.unicode
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                if online_rect.collidepoint(event.pos):
                    online = not online
                    field = "password" if online else "name"
                    password, error, confirm_create = "", "", False
                elif remember_rect.collidepoint(event.pos):
                    remember = not remember
                elif online and pass_rect.collidepoint(event.pos):
                    field = "password"
                elif name_rect.collidepoint(event.pos):
                    field = "name"
                elif save_rect.collidepoint(event.pos):
                    result = submit()
                    if result:
                        return result
                elif exit_rect.collidepoint(event.pos):
                    _quit()
