"""Blocking pygame dialogs (text input, scrollable lists, settings).

All dialogs draw on the fixed 800x600 logical canvas from :mod:`game.display`
(which scales it to the window), so no resize handling is needed and mouse
coordinates from ``display.events()`` / ``display.mouse_pos()`` are logical.
"""

from __future__ import annotations

import asyncio
import contextlib
import math

import pygame

from game import display, fonts, fx, gfx
from game.i18n import t
from shared import web

font = fonts.font

BTN_RED = ((231, 76, 60), (192, 57, 43))
BTN_GREEN = ((46, 204, 113), (39, 174, 96))
BTN_BLUE = ((52, 152, 219), (41, 128, 185))
BTN_PURPLE = ((155, 89, 182), (142, 68, 173))
BTN_ORANGE = ((230, 126, 34), (211, 84, 0))
BTN_GOLD = ((255, 195, 0), (220, 170, 0))


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def get_screen() -> pygame.Surface:
    return display.canvas()


def draw_rounded_rect(surface, color, rect, radius=12, border=0, border_color=None):
    gfx.rect(surface, color, rect, border_radius=radius)
    if border and border_color:
        gfx.rect(surface, border_color, rect, width=border, border_radius=radius)




def dim_overlay(surface: pygame.Surface, alpha: int = 160) -> None:
    fx.wash(surface, (0, 0, 0), alpha)


def center_box(surface: pygame.Surface, w: int, h: int) -> pygame.Rect:
    sw, sh = surface.get_size()
    return pygame.Rect(sw // 2 - w // 2, sh // 2 - h // 2, w, h)


def blit_center(surface, text_surf, center):
    surface.blit(text_surf, text_surf.get_rect(center=center))


def fit_text(text: str, max_width: int, size: int, color=(255, 255, 255)) -> pygame.Surface:
    """Render ``text`` at ``size``, shrinking the font until it fits ``max_width``."""
    while size > 12:
        surf = font(size).render(text, True, color)
        if surf.get_width() <= max_width:
            return surf
        size -= 2
    return font(12).render(text, True, color)


def draw_button(surface, rect, label, color, hover_color, hover_t=0.0, size=18, text_color=(255, 255, 255)):
    """A rounded button whose colour (and size) eases with ``hover_t`` (0..1)."""
    col = fx.lerp_color(color, hover_color, hover_t)
    grow = int(3 * hover_t)
    draw_rounded_rect(surface, col, rect.inflate(grow * 2, grow), radius=10)
    blit_center(surface, font(size).render(label, True, text_color), rect.center)


FOCUS_COLOR = (255, 255, 255)
FOCUS_GLOW = (120, 200, 255)


@contextlib.contextmanager
def key_repeat(delay: int = 350, interval: int = 55):
    """Held keys repeat while a menu is open (so holding an arrow scrolls); always switched off again."""
    pygame.key.set_repeat(delay, interval)
    try:
        yield
    finally:
        try:
            pygame.key.set_repeat()
        except pygame.error:  # pygame was shut down while the menu was open (e.g. the Exit button)
            pass


def draw_focus(surface, rect, radius=12, markers=False):
    """A clearly visible, softly pulsing focus ring around ``rect`` (optionally with ``>`` ``<`` markers)."""
    t = pygame.time.get_ticks() / 1000
    pulse = 0.5 + 0.5 * math.sin(t * 6)
    pad = 3 + int(pulse * 2)
    ring = rect.inflate(pad * 2, pad * 2)
    glow = gfx.surface((ring.w + 16, ring.h + 16), pygame.SRCALPHA)
    gfx.rect(glow, (*FOCUS_GLOW, 70 + int(60 * pulse)), glow.get_rect(), width=8, border_radius=radius + 4)
    surface.blit(glow, (ring.x - 8, ring.y - 8))
    gfx.rect(surface, FOCUS_COLOR, ring, width=3, border_radius=radius)
    if markers:
        bob = int(pulse * 4)
        cy, size = rect.centery, 9
        left, right = rect.left - 16 - bob, rect.right + 16 + bob
        gfx.polygon(surface, FOCUS_COLOR, [(left - size, cy - size), (left - size, cy + size), (left + 2, cy)])
        gfx.polygon(surface, FOCUS_COLOR, [(right + size, cy - size), (right + size, cy + size), (right - 2, cy)])


def union_rect(rects):
    rects = list(rects)
    return rects[0].unionall(rects[1:]) if len(rects) > 1 else rects[0]


async def pick_file(title="Select File", filetypes=(("All files", "*.*"),)):
    """Open a native file-picker dialog. Returns the path or ''.

    On the desktop the dialog is a separate process (see :mod:`game.filedialog`), so this loop keeps
    answering the window system while it is open.
    """
    if web.IS_WEB:
        extensions = [p[1:] for _label, patterns in filetypes for p in patterns.split() if p != "*.*"]
        return await web.pick_file(title, extensions, t("common.cancel"))
    from game import filedialog  # desktop only: the browser has no subprocesses

    fullscreen = display.is_fullscreen()
    display.set_fullscreen(False)  # a dialog would open behind a fullscreen game
    try:
        with contextlib.closing(filedialog.Picker(title, filetypes)) as picker:
            return await _wait_for_file(picker)
    finally:
        display.set_fullscreen(fullscreen)


async def _wait_for_file(picker):
    screen = get_screen()
    background = screen.copy()
    clock = pygame.time.Clock()
    started = False
    while True:
        screen = display.canvas()
        box = center_box(screen, min(560, screen.get_width() - 60), 200)
        cancel = pygame.Rect(box.centerx - 80, box.bottom - 56, 160, 36)
        screen.blit(background, (0, 0))
        dim_overlay(screen)
        draw_rounded_rect(screen, (30, 30, 45), box, radius=16, border=2, border_color=(100, 100, 160))
        message = t("filedialog.unavailable" if picker.failed else "filedialog.waiting")
        hint = t("filedialog.install" if picker.failed else "filedialog.hint")
        blit_center(screen, fit_text(message, box.w - 30, 30), (box.centerx, box.y + 50))
        blit_center(screen, fit_text(hint, box.w - 30, 18, (170, 170, 190)), (box.centerx, box.y + 92))
        draw_button(screen, cancel, t("common.close" if picker.failed else "common.cancel"), *BTN_RED,
                    hover_t=1.0 if cancel.collidepoint(display.mouse_pos()) else 0.0, size=16)
        display.present()
        clock.tick(display.FPS)
        await asyncio.sleep(0)

        for event in display.events():  # everything else aimed at the game is dropped, not replayed later
            if event.type == pygame.QUIT:
                pygame.event.post(pygame.event.Event(pygame.QUIT))
                return ""
            if event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                return ""
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and cancel.collidepoint(event.pos):
                return ""

        # The game captures the mouse while a button is held: start the dialog only once it is released.
        if not started and not any(pygame.mouse.get_pressed()):
            picker.start()
            started = True
        path = picker.poll() if started else None
        if path is not None and not picker.failed:
            display.events()  # drop whatever was typed or clicked while the dialog was closing
            return path


def _blink(timer_ms: float) -> bool:
    return (int(timer_ms) // 500) % 2 == 0


# ---------------------------------------------------------------------------
# Text input
# ---------------------------------------------------------------------------
async def draw_text_input(title, prompt, default="", password=False, max_len=64, hint=None):
    """Blocking text-entry dialog. Returns the text, or None if cancelled."""
    if web.IS_WEB:
        return await web.prompt(f"{title}: {prompt}", default, password, max_len,
                                t("common.ok"), t("common.cancel"))
    with key_repeat():
        return await _text_input(title, prompt, default, password, max_len, hint)


async def _text_input(title, prompt, default, password, max_len, hint):
    screen = get_screen()
    sw, _sh = screen.get_size()
    box_rect = center_box(screen, min(560, sw - 60), 240)
    background = screen.copy()
    clock = pygame.time.Clock()
    popin = fx.PopIn()
    text = default
    elapsed = 0.0

    while True:
        screen = display.canvas()
        elapsed += clock.get_time()
        screen.blit(background, (0, 0))
        dim_overlay(screen)
        draw_rounded_rect(screen, (30, 30, 45), box_rect, radius=16, border=2, border_color=(100, 100, 160))

        blit_center(screen, font(40).render(title, True, (255, 255, 255)), (box_rect.centerx, box_rect.y + 38))
        screen.blit(font(22).render(prompt, True, (190, 190, 210)), (box_rect.x + 20, box_rect.y + 70))

        input_rect = pygame.Rect(box_rect.x + 20, box_rect.y + 100, box_rect.w - 40, 44)
        draw_rounded_rect(screen, (50, 50, 70), input_rect, radius=8, border=2, border_color=(130, 130, 200))
        shown = "*" * len(text) if password else text
        surf = font(26).render(shown, True, (255, 255, 255))
        i = 0
        while surf.get_width() > input_rect.w - 20 and i < len(shown):
            i += 1
            surf = font(26).render(shown[i:], True, (255, 255, 255))
        screen.blit(surf, (input_rect.x + 10, input_rect.y + (input_rect.h - surf.get_height()) // 2))
        if _blink(elapsed):
            cx = input_rect.x + 10 + surf.get_width() + 1
            gfx.line(screen, (255, 255, 255), (cx, input_rect.y + 6), (cx, input_rect.bottom - 6), 2)

        hint_surf = font(16).render(hint or t("input.hint"), True, (140, 140, 160))
        blit_center(screen, hint_surf, (box_rect.centerx, box_rect.bottom - 22))

        popin.apply(screen)
        display.present()
        clock.tick(display.FPS)
        await asyncio.sleep(0)  # let the browser draw and deliver input

        for event in display.events():
            if event.type == pygame.QUIT:
                return None
            if event.type == pygame.KEYDOWN:
                if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    return text
                if event.key == pygame.K_ESCAPE:
                    return None
                if event.key == pygame.K_BACKSPACE:
                    text = text[:-1]
                elif event.unicode and event.unicode.isprintable() and len(text) < max_len:
                    text += event.unicode


# ---------------------------------------------------------------------------
# Scrollable list
# ---------------------------------------------------------------------------
async def draw_scrollable_list(title, rows, columns, action_buttons_per_row=None, close_label=None,
                         extra_info=None, footer_buttons=None):
    """Show a scrollable table dialog (mouse or keyboard).

    ``action_buttons_per_row``: list of dicts (label/color/hover/value) drawn on each row.
    ``footer_buttons``: list of dicts drawn next to the close button.

    Keyboard: Up/Down (and PageUp/PageDown/Home/End) pick a row, Left/Right pick a button of that row or of the
    footer, Down past the last row (or Tab) moves to the footer, Enter activates, Escape closes.

    Returns ``(row_index, value)`` for a row button, ``("footer", value)`` for a footer button, or ``None``.
    """
    with key_repeat():
        return await _scrollable_list(title, rows, columns, action_buttons_per_row, close_label, extra_info, footer_buttons)


async def _scrollable_list(title, rows, columns, action_buttons_per_row, close_label, extra_info, footer_buttons):
    screen = get_screen()
    sw, sh = screen.get_size()
    background = screen.copy()
    close_label = close_label or t("common.close")

    PADDING, ROW_H, HEADER_H, BTN_W, BTN_H, BTN_GAP = 30, 44, 36, 80, 30, 6
    box_rect = center_box(screen, min(700, sw - 40), min(sh - 60, 560))
    content_x = box_rect.x + PADDING
    content_w = box_rect.w - PADDING * 2

    btn_defs = action_buttons_per_row or []
    footer = footer_buttons or []
    num_rows = len(rows)
    btn_area_w = len(btn_defs) * (BTN_W + BTN_GAP) if btn_defs else 0
    text_area_w = content_w - btn_area_w
    total_weight = sum(w for _, w in columns) or 1
    col_widths = [int(text_area_w * w / total_weight) for _, w in columns]

    info_h = len(extra_info) * 28 if extra_info else 0
    CLOSE_BTN_H = 54
    list_top = box_rect.y + 60 + info_h + HEADER_H
    list_area_h = box_rect.bottom - CLOSE_BTN_H - list_top
    list_rect = pygame.Rect(box_rect.x, list_top, box_rect.w, list_area_h)
    max_scroll = max(0, num_rows * ROW_H - list_area_h)
    page = max(1, list_area_h // ROW_H - 1)

    def row_button_rect(row_y, j):
        bx = box_rect.right - PADDING - btn_area_w + j * (BTN_W + BTN_GAP)
        return pygame.Rect(bx, row_y + (ROW_H - BTN_H) // 2, BTN_W, BTN_H)

    buttons_total = len(footer) + 1
    fw = 150
    footer_rects = []
    start_x = box_rect.centerx - (buttons_total * fw + (buttons_total - 1) * 10) // 2
    for i in range(buttons_total):
        footer_rects.append(pygame.Rect(start_x + i * (fw + 10), box_rect.bottom - CLOSE_BTN_H + 8, fw, 36))
    close_rect = footer_rects[-1]

    clock = pygame.time.Clock()
    popin = fx.PopIn()
    hover = fx.HoverAnim()
    scroll_offset = 0
    zone = "rows" if num_rows else "footer"   # which group the keyboard focus is in
    sel_row, sel_btn = 0, 0                   # focused row / its focused action button
    sel_footer = 0 if footer else len(footer_rects) - 1
    last_mouse = display.mouse_pos()

    def reveal(row):
        nonlocal scroll_offset
        top = row * ROW_H
        if top < scroll_offset:
            scroll_offset = top
        elif top + ROW_H > scroll_offset + list_area_h:
            scroll_offset = top + ROW_H - list_area_h
        scroll_offset = max(0, min(max_scroll, scroll_offset))

    while True:
        screen = display.canvas()
        dt = clock.get_time() / 1000
        mouse = display.mouse_pos()
        if mouse != last_mouse:  # the mouse moves the focus too, so both inputs always agree
            last_mouse = mouse
            if list_rect.collidepoint(mouse) and num_rows:
                hovered = (mouse[1] - list_top + scroll_offset) // ROW_H
                if 0 <= hovered < num_rows:
                    zone, sel_row = "rows", hovered
                    for j in range(len(btn_defs)):
                        if row_button_rect(list_top + hovered * ROW_H - scroll_offset, j).collidepoint(mouse):
                            sel_btn = j
            for idx, r in enumerate(footer_rects):
                if r.collidepoint(mouse):
                    zone, sel_footer = "footer", idx

        screen.blit(background, (0, 0))
        dim_overlay(screen)
        draw_rounded_rect(screen, (28, 28, 42), box_rect, radius=16, border=2, border_color=(100, 100, 160))
        blit_center(screen, font(36).render(title, True, (255, 255, 255)), (box_rect.centerx, box_rect.y + 34))

        y = box_rect.y + 60
        for line in extra_info or []:
            screen.blit(font(18).render(line, True, (220, 220, 100)), (content_x, y))
            y += 28

        hx = content_x
        for (hdr, _), cw in zip(columns, col_widths):
            screen.blit(font(18).render(hdr, True, (160, 160, 200)), (hx, y + 8))
            hx += cw
        gfx.line(screen, (80, 80, 120), (content_x, y + HEADER_H - 2),
                         (content_x + content_w, y + HEADER_H - 2), 1)
        y += HEADER_H

        screen.set_clip(list_rect.clip(screen.get_rect()))
        for i, row in enumerate(rows):
            ry = y + i * ROW_H - scroll_offset
            if ry + ROW_H < list_rect.top or ry > list_rect.bottom:
                continue
            row_rect = pygame.Rect(content_x, ry, content_w, ROW_H - 2)
            focused = zone == "rows" and i == sel_row
            if focused:
                gfx.rect(screen, (62, 74, 128), row_rect, border_radius=6)
                gfx.rect(screen, FOCUS_GLOW, (row_rect.x, row_rect.y + 4, 4, row_rect.h - 8), border_radius=2)
            elif i % 2 == 0:
                gfx.rect(screen, (35, 35, 52), row_rect, border_radius=6)
            rx = content_x + (8 if focused else 0)
            for col_val, cw in zip(row, col_widths):
                cell = font(16).render(str(col_val), True, (255, 255, 255) if focused else (220, 220, 220))
                clip = pygame.Rect(0, 0, max(1, cw - 8), cell.get_height())
                screen.blit(cell, (rx + 4, ry + (ROW_H - cell.get_height()) // 2), clip)
                rx += cw
            for j, bdef in enumerate(btn_defs):
                br = row_button_rect(ry, j)
                is_sel = focused and j == sel_btn
                h = hover.update(("row", i, j), is_sel, dt)
                draw_rounded_rect(screen, fx.lerp_color(bdef.get("color", (60, 60, 60)),
                                                        bdef.get("hover", (80, 80, 80)), h), br, radius=6)
                blit_center(screen, font(14).render(bdef["label"], True, (255, 255, 255)), br.center)
                if is_sel:
                    draw_focus(screen, br, radius=8)
        screen.set_clip(None)

        total_list_h = num_rows * ROW_H
        if total_list_h > list_area_h:
            sb_h = max(30, int(list_area_h * list_area_h / total_list_h))
            sb_y = y + int(scroll_offset / total_list_h * list_area_h)
            gfx.rect(screen, (100, 100, 140), (box_rect.right - 10, sb_y, 6, sb_h), border_radius=3)

        labels = [(fb["label"], fb.get("color", (52, 80, 160)), fb.get("hover", (70, 100, 190))) for fb in footer]
        labels.append((close_label, (110, 40, 40), (150, 60, 50)))
        for idx, (label, color, hover_color) in enumerate(labels):
            is_sel = zone == "footer" and idx == sel_footer
            h = hover.update(("footer", idx), is_sel, dt)
            draw_button(screen, footer_rects[idx], label, color, hover_color, h, 16)
            if is_sel:
                draw_focus(screen, footer_rects[idx], radius=10)

        popin.apply(screen)
        display.present()
        clock.tick(display.FPS)
        await asyncio.sleep(0)  # let the browser draw and deliver input

        for event in display.events(scroll=True):
            if event.type == pygame.QUIT:
                return None
            if event.type == pygame.MOUSEWHEEL:
                scroll_offset = max(0, min(max_scroll, scroll_offset - event.y * ROW_H * 2))  # y is fractional for touch
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                if close_rect.collidepoint(event.pos):
                    return None
                for idx, fb in enumerate(footer):
                    if footer_rects[idx].collidepoint(event.pos):
                        return ("footer", fb["value"])
                if list_rect.collidepoint(event.pos):
                    for i in range(num_rows):
                        ry = y + i * ROW_H - scroll_offset
                        for j, bdef in enumerate(btn_defs):
                            if row_button_rect(ry, j).collidepoint(event.pos):
                                return (i, bdef["value"])
            elif event.type == pygame.KEYDOWN:
                key = event.key
                if key == pygame.K_ESCAPE:
                    return None
                if key == pygame.K_TAB:
                    if num_rows:
                        zone = "footer" if zone == "rows" else "rows"
                        if zone == "rows":
                            reveal(sel_row)
                elif zone == "rows":
                    if key == pygame.K_UP:
                        sel_row = max(0, sel_row - 1)
                    elif key == pygame.K_DOWN:
                        if sel_row < num_rows - 1:
                            sel_row += 1
                        else:
                            zone = "footer"
                    elif key == pygame.K_PAGEUP:
                        sel_row = max(0, sel_row - page)
                    elif key == pygame.K_PAGEDOWN:
                        sel_row = min(num_rows - 1, sel_row + page)
                    elif key == pygame.K_HOME:
                        sel_row = 0
                    elif key == pygame.K_END:
                        sel_row = num_rows - 1
                    elif key == pygame.K_LEFT:
                        sel_btn = max(0, sel_btn - 1)
                    elif key == pygame.K_RIGHT:
                        sel_btn = min(len(btn_defs) - 1, sel_btn + 1) if btn_defs else 0
                    elif key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE) and btn_defs:
                        return (sel_row, btn_defs[sel_btn]["value"])
                    reveal(sel_row)
                else:  # footer
                    if key == pygame.K_LEFT:
                        sel_footer = max(0, sel_footer - 1)
                    elif key == pygame.K_RIGHT:
                        sel_footer = min(len(footer_rects) - 1, sel_footer + 1)
                    elif key == pygame.K_UP and num_rows:
                        zone = "rows"
                        reveal(sel_row)
                    elif key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
                        return None if sel_footer == len(footer_rects) - 1 else ("footer", footer[sel_footer]["value"])


# ---------------------------------------------------------------------------
# Settings screen
# ---------------------------------------------------------------------------
_ITEM_H = 50
_CAT_H = 44  # one category button in the settings sidebar
_SLIDER_W = 160


def _is_true(val) -> bool:
    return str(val).lower() in ("true", "1", "yes")


def _control_rects(d, item_rect):
    """Hit rectangles for one settings row's controls (shared by drawing and clicks)."""
    iy, right = item_rect.y, item_rect.right
    cy = iy + (_ITEM_H - 28) // 2
    kind = d["type"]
    if kind == "bool":
        return {"toggle": pygame.Rect(right - 70, cy, 70, 28)}
    if kind == "select":
        return {"left": pygame.Rect(right - 200, cy, 28, 28), "right": pygame.Rect(right - 30, cy, 28, 28)}
    if kind in ("int", "float"):
        return {"left": pygame.Rect(right - 140, cy, 28, 28), "right": pygame.Rect(right - 30, cy, 28, 28)}
    if kind == "slider":
        return {"slider": pygame.Rect(right - _SLIDER_W - 10, iy + (_ITEM_H - 12) // 2, _SLIDER_W, 12)}
    if kind == "action":
        return {"action": pygame.Rect(right - 130, iy + (_ITEM_H - 30) // 2, 130, 30)}
    if kind == "key":
        return {"key": pygame.Rect(right - 140, iy + (_ITEM_H - 30) // 2, 140, 30)}
    return {}  # section / info rows have no control


# width a row's control takes up on the right, so its label can be fitted into what is left
_CONTROL_ROOM = {"bool": 70, "select": 200, "int": 140, "float": 140, "slider": _SLIDER_W + 70, "action": 130, "key": 140}


def _arrow(screen, rect, glyph, mouse, val_font):
    hovered = rect.collidepoint(mouse)
    gfx.rect(screen, (80, 80, 120) if hovered else (55, 55, 85), rect, border_radius=6)
    blit_center(screen, val_font.render(glyph, True, (255, 255, 255)), rect.center)


def _adjust(d, values, direction):
    """Change one settings row by a single step (``direction`` -1 or +1); shared by mouse and keyboard."""
    key, kind = d.get("key"), d["type"]
    val = values.get(key)
    if kind == "bool":
        values[key] = str(not _is_true(val))
    elif kind == "select":
        options = d.get("options", [])
        if options:
            idx = options.index(val) if val in options else 0
            values[key] = options[(idx + direction) % len(options)]
    elif kind in ("int", "float"):
        step, lo, hi = d.get("step", 1), d.get("min", 0), d.get("max", 9999)
        try:
            num = float(val) if kind == "float" else int(float(val))
        except (TypeError, ValueError):
            num = d.get("default", 0)
        num = max(lo, min(hi, num + direction * step))
        values[key] = str(int(num) if kind == "int" else round(num, 3))
    elif kind == "slider":
        lo, hi = d.get("min", 0.0), d.get("max", 1.0)
        try:
            cur = float(val)
        except (TypeError, ValueError):
            cur = lo
        values[key] = str(round(max(lo, min(hi, cur + direction * (hi - lo) / 20)), 3))


async def draw_settings_screen(settings_defs, current_values):
    """Settings dialog. ``current_values`` (str -> str) is modified in place and returned.

    Every ``section`` row starts a category: the categories are listed down the left and the rows of the
    selected one are shown on the right. Row types: section, int, float, select (with optional ``labels``
    mapping), bool, slider, action, key (click/Enter, then press the new key) and info (a read-only
    ``label`` and ``value``).

    Keyboard: Up/Down pick a row (and carry on into the next category), PageUp/PageDown change the category,
    Home/End jump to the first row / the Close button, Left/Right change a value, Enter toggles a switch, runs
    an action or starts key capture, Escape closes. The mouse works on everything too.
    """
    with key_repeat():
        return await _settings_screen(settings_defs, current_values)


async def _settings_screen(settings_defs, current_values):
    screen = get_screen()
    sw, sh = screen.get_size()
    background = screen.copy()

    box_w, box_h = min(880, sw - 40), min(sh - 40, 640)
    box_rect = center_box(screen, box_w, box_h)
    TITLE_H, CLOSE_H = 64, 56
    top = box_rect.y + TITLE_H
    bottom = box_rect.bottom - CLOSE_H
    area_h = bottom - top
    side_w = 190 if box_w >= 700 else 140
    side_rect = pygame.Rect(box_rect.x + 16, top, side_w, area_h)
    list_rect = pygame.Rect(side_rect.right + 16, top, box_rect.right - 18 - side_rect.right - 16, area_h)
    close_rect = pygame.Rect(box_rect.centerx - 80, bottom + 10, 160, 34)

    # categories: each ``section`` row starts one; rows before the first section get a nameless one
    categories: list[tuple[str, list[int]]] = []
    for index, d in enumerate(settings_defs):
        if d["type"] == "section":
            categories.append((d.get("label", ""), []))
        else:
            if not categories:
                categories.append(("", []))
            categories[-1][1].append(index)
    categories = [c for c in categories if c[1]] or [("", [])]
    cat_of = {index: ci for ci, (_label, rows) in enumerate(categories) for index in rows}

    focusable = [i for i, d in enumerate(settings_defs) if d["type"] not in ("section", "info")]
    focus = focusable[0] if focusable else -1   # index into settings_defs, or -2 for the Close button
    active = cat_of.get(focus, 0)               # the category shown on the right
    scroll_offset = 0
    dragging = None
    capturing = None
    clock = pygame.time.Clock()
    popin = fx.PopIn()
    last_mouse = display.mouse_pos()

    def cat_rect(ci):
        return pygame.Rect(side_rect.x, side_rect.y + ci * (_CAT_H + 6), side_rect.w, _CAT_H)

    def total_h():
        return len(categories[active][1]) * _ITEM_H

    def max_scroll():
        return max(0, total_h() - area_h)

    def reveal(index):
        nonlocal scroll_offset
        y0 = categories[active][1].index(index) * _ITEM_H
        if y0 < scroll_offset:
            scroll_offset = y0
        elif y0 + _ITEM_H > scroll_offset + area_h:
            scroll_offset = y0 + _ITEM_H - area_h
        scroll_offset = max(0, min(max_scroll(), scroll_offset))

    def set_focus(index):
        nonlocal focus, active, scroll_offset
        focus = index
        if index >= 0:
            if cat_of[index] != active:
                active, scroll_offset = cat_of[index], 0
            reveal(index)

    def select_category(ci):
        nonlocal focus, active, scroll_offset, capturing
        active, scroll_offset, capturing = ci, 0, None
        first = next((i for i in categories[ci][1] if i in focusable), None)
        focus = first if first is not None else -2

    def move(delta):
        if focus == -2:
            if delta < 0 and focusable:
                set_focus(focusable[-1])
            return
        new = focusable.index(focus) + delta
        if new >= len(focusable):
            set_focus(-2)
        else:
            set_focus(focusable[max(0, new)])

    def layout():
        y = top - scroll_offset
        for index in categories[active][1]:
            yield index, settings_defs[index], y, _ITEM_H, pygame.Rect(list_rect.x + 14, y, list_rect.w - 34, _ITEM_H)
            y += _ITEM_H

    def display_value(d, val):
        if d["type"] == "select":
            return d.get("labels", {}).get(val, str(val))
        return str(val)

    while True:
        screen = display.canvas()
        mouse = display.mouse_pos()
        if mouse != last_mouse:  # moving the mouse over a row focuses it
            last_mouse = mouse
            if list_rect.collidepoint(mouse):
                for index, d, iy, h, _ in layout():
                    if d["type"] not in ("section", "info") and iy <= mouse[1] < iy + h:
                        focus = index
            elif close_rect.collidepoint(mouse):
                focus = -2
        screen.blit(background, (0, 0))
        dim_overlay(screen)
        draw_rounded_rect(screen, (28, 28, 42), box_rect, radius=16, border=2, border_color=(100, 100, 160))
        blit_center(screen, font(38).render(t("settings.title"), True, (255, 255, 255)),
                    (box_rect.centerx, box_rect.y + 34))

        for ci, (label, _rows) in enumerate(categories):  # the category list
            r = cat_rect(ci)
            on = ci == active
            gfx.rect(screen, (50, 58, 105) if on else ((42, 44, 70) if r.collidepoint(mouse) else (34, 34, 52)), r,
                     border_radius=8)
            if on:
                gfx.rect(screen, FOCUS_GLOW, (r.x, r.y + 8, 4, r.h - 16), border_radius=2)
            name = fit_text(label, r.w - 28, 20, (255, 255, 255) if on else (190, 190, 210))
            screen.blit(name, (r.x + 16, r.centery - name.get_height() // 2))
        gfx.line(screen, (70, 70, 110), (list_rect.x - 8, top), (list_rect.x - 8, bottom), 1)

        screen.set_clip(list_rect.clip(screen.get_rect()))
        for index, d, iy, h, item_rect in layout():
            kind = d["type"]
            if iy + h < top or iy > bottom:
                continue
            focused = index == focus
            row_rect = pygame.Rect(list_rect.x, iy + 3, list_rect.w - 8, h - 6)
            if focused:
                gfx.rect(screen, (50, 58, 105), row_rect, border_radius=6)
                gfx.rect(screen, FOCUS_GLOW, (row_rect.x, row_rect.y + 5, 4, row_rect.h - 10), border_radius=2)
            room = item_rect.w - _CONTROL_ROOM.get(kind, 0) - 12
            lbl = fit_text(d["label"], room, 20, (255, 255, 255) if focused else (210, 210, 210))
            screen.blit(lbl, (item_rect.x + (4 if focused else 0), iy + (_ITEM_H - lbl.get_height()) // 2))

            key = d.get("key")
            val = current_values.get(key) if key else None
            rects = _control_rects(d, item_rect)
            val_font = font(20)

            if kind == "info":
                text = fit_text(str(d.get("value", "")), item_rect.w - lbl.get_width() - 24, 20, (220, 220, 100))
                screen.blit(text, (item_rect.right - text.get_width(), iy + (_ITEM_H - text.get_height()) // 2))
            elif kind == "bool":
                on = _is_true(val)
                gfx.rect(screen, (46, 160, 90) if on else (80, 30, 30), rects["toggle"], border_radius=14)
                blit_center(screen, val_font.render(t("common.on") if on else t("common.off"), True, (255, 255, 255)),
                            rects["toggle"].center)
            elif kind == "select":
                _arrow(screen, rects["left"], "<", mouse, val_font)
                _arrow(screen, rects["right"], ">", mouse, val_font)
                text = val_font.render(display_value(d, val), True, (220, 220, 100))
                blit_center(screen, text, ((rects["left"].right + rects["right"].left) // 2, rects["left"].centery))
            elif kind in ("int", "float"):
                _arrow(screen, rects["left"], "-", mouse, val_font)
                _arrow(screen, rects["right"], "+", mouse, val_font)
                text = val_font.render(d.get("display_fmt", "{}").format(val) if val is not None else "?",
                                       True, (220, 220, 100))
                blit_center(screen, text, ((rects["left"].right + rects["right"].left) // 2, rects["left"].centery))
            elif kind == "slider":
                sl = rects["slider"]
                mi, ma = d.get("min", 0.0), d.get("max", 1.0)
                try:
                    frac = max(0.0, min(1.0, (float(val) - mi) / (ma - mi)))
                except (TypeError, ValueError, ZeroDivisionError):
                    frac = 0.0
                gfx.rect(screen, (60, 60, 80), sl, border_radius=6)
                gfx.rect(screen, (100, 180, 255), (sl.x, sl.y, int(sl.w * frac), sl.h), border_radius=6)
                gfx.circle(screen, (200, 220, 255), (sl.x + int(sl.w * frac), sl.centery), 8)
                try:
                    shown = f"{float(val):.2f}"
                except (TypeError, ValueError):
                    shown = "?"
                screen.blit(val_font.render(shown, True, (220, 220, 100)), (sl.x - 52, iy + (_ITEM_H - 20) // 2))
            elif kind == "action":
                r = rects["action"]
                gfx.rect(screen, (70, 70, 130) if focused else (50, 50, 100), r, border_radius=8)
                blit_center(screen, font(16).render(d.get("btn_label", "…"), True, (255, 255, 255)), r.center)
            elif kind == "key":
                r = rects["key"]
                waiting = capturing == key
                gfx.rect(screen, (150, 110, 40) if waiting else ((70, 70, 130) if focused else (50, 50, 100)),
                                 r, border_radius=8)
                label = t("settings.press_key") if waiting else str(val).upper()
                blit_center(screen, font(16).render(label, True, (255, 255, 255)), r.center)
            if focused and rects:
                draw_focus(screen, union_rect(rects.values()).inflate(6, 4), radius=10)
        screen.set_clip(None)

        if total_h() > area_h:
            sb_h = max(30, int(area_h * area_h / total_h()))
            sb_y = top + int(scroll_offset / total_h() * area_h)
            gfx.rect(screen, (100, 100, 140), (list_rect.right - 8, sb_y, 6, sb_h), border_radius=3)

        draw_button(screen, close_rect, t("common.close"), (110, 40, 40), (150, 60, 50),
                    1.0 if focus == -2 else 0.0, 16)
        if focus == -2:
            draw_focus(screen, close_rect, radius=10)

        popin.apply(screen)
        display.present()
        clock.tick(display.FPS)
        await asyncio.sleep(0)  # let the browser draw and deliver input

        for event in display.events(scroll=True):
            if event.type == pygame.QUIT:
                return current_values
            if event.type == pygame.KEYDOWN:
                key = event.key
                if capturing:
                    if key != pygame.K_ESCAPE:
                        current_values[capturing] = pygame.key.name(key)
                    capturing = None
                    continue
                if key == pygame.K_ESCAPE:
                    return current_values
                if key == pygame.K_UP:
                    move(-1)
                elif key in (pygame.K_DOWN, pygame.K_TAB):
                    move(-1 if event.mod & pygame.KMOD_SHIFT and key == pygame.K_TAB else 1)
                elif key in (pygame.K_PAGEUP, pygame.K_PAGEDOWN):
                    select_category((active + (-1 if key == pygame.K_PAGEUP else 1)) % len(categories))
                elif key == pygame.K_HOME and focusable:
                    set_focus(focusable[0])
                elif key == pygame.K_END:
                    set_focus(-2)
                elif focus == -2:
                    if key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE):
                        return current_values
                elif key in (pygame.K_LEFT, pygame.K_RIGHT) and focus >= 0:
                    d = settings_defs[focus]
                    if d["type"] in ("bool", "select", "int", "float", "slider"):
                        _adjust(d, current_values, -1 if key == pygame.K_LEFT else 1)
                elif key in (pygame.K_RETURN, pygame.K_KP_ENTER, pygame.K_SPACE) and focus >= 0:
                    d = settings_defs[focus]
                    if d["type"] in ("bool", "select"):
                        _adjust(d, current_values, 1)
                    elif d["type"] == "action" and d.get("action"):
                        await web.call(d["action"]())
                    elif d["type"] == "key":
                        capturing = d.get("key")
            if event.type == pygame.MOUSEWHEEL and list_rect.collidepoint(display.mouse_pos()):
                scroll_offset = max(0, min(max_scroll(), scroll_offset - event.y * _ITEM_H * 2))
            if event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                dragging = None
            if event.type == pygame.MOUSEMOTION and dragging:
                for _i, d, _iy, _h, item_rect in layout():
                    if d.get("key") == dragging:
                        _update_slider(d, current_values, event.pos, _control_rects(d, item_rect)["slider"])
                        break
            if event.type != pygame.MOUSEBUTTONDOWN or event.button != 1:
                continue
            if close_rect.collidepoint(event.pos):
                return current_values
            capturing = None
            for ci in range(len(categories)):
                if cat_rect(ci).collidepoint(event.pos):
                    select_category(ci)
                    break
            if not list_rect.collidepoint(event.pos):
                continue
            for index, d, iy, h, item_rect in layout():
                kind = d["type"]
                if kind in ("section", "info") or iy + h < top or iy > bottom:
                    continue
                focus = index if iy <= event.pos[1] < iy + h else focus
                key = d.get("key")
                rects = _control_rects(d, item_rect)
                if kind == "bool" and rects["toggle"].collidepoint(event.pos):
                    _adjust(d, current_values, 1)
                elif kind in ("select", "int", "float"):
                    if rects["left"].collidepoint(event.pos):
                        _adjust(d, current_values, -1)
                    elif rects["right"].collidepoint(event.pos):
                        _adjust(d, current_values, 1)
                elif kind == "slider" and rects["slider"].collidepoint(event.pos):
                    dragging = key
                    _update_slider(d, current_values, event.pos, rects["slider"])
                elif kind == "action" and rects["action"].collidepoint(event.pos):
                    if d.get("action"):
                        await web.call(d["action"]())
                elif kind == "key" and rects["key"].collidepoint(event.pos):
                    capturing = key


def _update_slider(d, current_values, mouse_pos, sl_rect):
    lo, hi = d.get("min", 0.0), d.get("max", 1.0)
    frac = max(0.0, min(1.0, (mouse_pos[0] - sl_rect.x) / sl_rect.w))
    current_values[d.get("key")] = str(round(lo + frac * (hi - lo), 3))
