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

from game import display, fonts, fx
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
    pygame.draw.rect(surface, color, rect, border_radius=radius)
    if border and border_color:
        pygame.draw.rect(surface, border_color, rect, width=border, border_radius=radius)


_dim_cache: dict[tuple[int, int, int], pygame.Surface] = {}


def dim_overlay(surface: pygame.Surface, alpha: int = 160) -> None:
    if fx.lite():
        keep = 255 - alpha
        surface.fill((keep, keep, keep), special_flags=pygame.BLEND_RGB_MULT)
        return
    key = (*surface.get_size(), alpha)
    overlay = _dim_cache.get(key)
    if overlay is None:
        overlay = pygame.Surface(surface.get_size(), pygame.SRCALPHA)
        overlay.fill((0, 0, 0, alpha))
        _dim_cache[key] = overlay
    surface.blit(overlay, (0, 0))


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
    glow = pygame.Surface((ring.w + 16, ring.h + 16), pygame.SRCALPHA)
    pygame.draw.rect(glow, (*FOCUS_GLOW, 70 + int(60 * pulse)), glow.get_rect(), width=8, border_radius=radius + 4)
    surface.blit(glow, (ring.x - 8, ring.y - 8))
    pygame.draw.rect(surface, FOCUS_COLOR, ring, width=3, border_radius=radius)
    if markers:
        bob = int(pulse * 4)
        cy, size = rect.centery, 9
        left, right = rect.left - 16 - bob, rect.right + 16 + bob
        pygame.draw.polygon(surface, FOCUS_COLOR, [(left - size, cy - size), (left - size, cy + size), (left + 2, cy)])
        pygame.draw.polygon(surface, FOCUS_COLOR, [(right + size, cy - size), (right + size, cy + size), (right - 2, cy)])


def union_rect(rects):
    rects = list(rects)
    return rects[0].unionall(rects[1:]) if len(rects) > 1 else rects[0]


async def pick_file(title="Select File", filetypes=(("All files", "*.*"),)):
    """Open a native OS file-picker dialog. Returns the path or ''."""
    if web.IS_WEB:
        extensions = [p[1:] for _label, patterns in filetypes for p in patterns.split() if p != "*.*"]
        return await web.pick_file(title, extensions, t("common.cancel"))
    try:
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askopenfilename(title=title, filetypes=filetypes)
        root.destroy()
        return path or ""
    except Exception as exc:  # tkinter missing or no display
        print(f"File dialog error: {exc}")
        return ""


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
            pygame.draw.line(screen, (255, 255, 255), (cx, input_rect.y + 6), (cx, input_rect.bottom - 6), 2)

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
        pygame.draw.line(screen, (80, 80, 120), (content_x, y + HEADER_H - 2),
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
                pygame.draw.rect(screen, (62, 74, 128), row_rect, border_radius=6)
                pygame.draw.rect(screen, FOCUS_GLOW, (row_rect.x, row_rect.y + 4, 4, row_rect.h - 8), border_radius=2)
            elif i % 2 == 0:
                pygame.draw.rect(screen, (35, 35, 52), row_rect, border_radius=6)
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
            pygame.draw.rect(screen, (100, 100, 140), (box_rect.right - 10, sb_y, 6, sb_h), border_radius=3)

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
_SECTION_H = 32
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
    return {}


def _arrow(screen, rect, glyph, mouse, val_font):
    hovered = rect.collidepoint(mouse)
    pygame.draw.rect(screen, (80, 80, 120) if hovered else (55, 55, 85), rect, border_radius=6)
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

    Row types: section, int, float, select (with optional ``labels`` mapping), bool, slider, action,
    key (click/Enter, then press the new key).

    Keyboard: Up/Down (PageUp/PageDown/Home/End) pick a row, Left/Right change its value, Enter toggles a
    switch, runs an action or starts key capture, Escape closes.
    """
    with key_repeat():
        return await _settings_screen(settings_defs, current_values)


async def _settings_screen(settings_defs, current_values):
    screen = get_screen()
    sw, sh = screen.get_size()
    background = screen.copy()

    PADDING = 30
    box_w, box_h = min(560, sw - 40), min(sh - 40, 620)
    box_rect = center_box(screen, box_w, box_h)
    TITLE_H, CLOSE_H = 60, 52
    top = box_rect.y + TITLE_H
    bottom = box_rect.bottom - CLOSE_H
    area_h = bottom - top
    list_rect = pygame.Rect(box_rect.x, top, box_w, area_h)

    heights = [_SECTION_H if d["type"] == "section" else _ITEM_H for d in settings_defs]
    total_h = sum(heights)
    max_scroll = max(0, total_h - area_h)
    scroll_offset = 0
    dragging = None
    capturing = None
    clock = pygame.time.Clock()
    popin = fx.PopIn()
    close_rect = pygame.Rect(box_rect.centerx - 80, bottom + 10, 160, 34)

    focusable = [i for i, d in enumerate(settings_defs) if d["type"] != "section"]
    focus = focusable[0] if focusable else -1   # index into settings_defs, or -2 for the Close button
    last_mouse = display.mouse_pos()

    def row_top(index):
        return sum(heights[:index])

    def reveal(index):
        nonlocal scroll_offset
        if index < 0:
            return
        y0 = row_top(index)
        if index == focusable[0] and y0 > 0:  # the first row: show its section heading too
            y0 = 0
        if y0 < scroll_offset:
            scroll_offset = y0
        elif y0 + heights[index] > scroll_offset + area_h:
            scroll_offset = y0 + heights[index] - area_h
        scroll_offset = max(0, min(max_scroll, scroll_offset))

    def move(delta):
        nonlocal focus
        if focus == -2:
            if delta < 0 and focusable:
                focus = focusable[-1]
            return
        pos = focusable.index(focus)
        new = pos + delta
        if new >= len(focusable):
            focus = -2
        else:
            focus = focusable[max(0, new)]
        reveal(focus)

    def layout():
        y = top - scroll_offset
        for index, (d, h) in enumerate(zip(settings_defs, heights)):
            yield index, d, y, h, pygame.Rect(box_rect.x + PADDING, y, box_w - PADDING * 2, h)
            y += h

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
                    if d["type"] != "section" and iy <= mouse[1] < iy + h:
                        focus = index
            elif close_rect.collidepoint(mouse):
                focus = -2
        screen.blit(background, (0, 0))
        dim_overlay(screen)
        draw_rounded_rect(screen, (28, 28, 42), box_rect, radius=16, border=2, border_color=(100, 100, 160))
        blit_center(screen, font(38).render(t("settings.title"), True, (255, 255, 255)),
                    (box_rect.centerx, box_rect.y + 34))

        screen.set_clip(list_rect.clip(screen.get_rect()))
        for index, d, iy, h, item_rect in layout():
            kind = d["type"]
            if iy + h < top or iy > bottom:
                continue
            if kind == "section":
                lbl = font(16).render(d.get("label", ""), True, (150, 150, 200))
                screen.blit(lbl, (item_rect.x, iy + (_SECTION_H - lbl.get_height()) // 2))
                pygame.draw.line(screen, (70, 70, 110), (item_rect.x, iy + _SECTION_H - 4),
                                 (item_rect.right, iy + _SECTION_H - 4), 1)
                continue

            focused = index == focus
            row_rect = pygame.Rect(box_rect.x + 8, iy + 3, box_w - 16, h - 6)
            if focused:
                pygame.draw.rect(screen, (50, 58, 105), row_rect, border_radius=6)
                pygame.draw.rect(screen, FOCUS_GLOW, (row_rect.x, row_rect.y + 5, 4, row_rect.h - 10), border_radius=2)
            lbl = font(20).render(d["label"], True, (255, 255, 255) if focused else (210, 210, 210))
            screen.blit(lbl, (item_rect.x + (4 if focused else 0), iy + (_ITEM_H - lbl.get_height()) // 2))

            key = d.get("key")
            val = current_values.get(key) if key else None
            rects = _control_rects(d, item_rect)
            val_font = font(20)

            if kind == "bool":
                on = _is_true(val)
                pygame.draw.rect(screen, (46, 160, 90) if on else (80, 30, 30), rects["toggle"], border_radius=14)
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
                pygame.draw.rect(screen, (60, 60, 80), sl, border_radius=6)
                pygame.draw.rect(screen, (100, 180, 255), (sl.x, sl.y, int(sl.w * frac), sl.h), border_radius=6)
                pygame.draw.circle(screen, (200, 220, 255), (sl.x + int(sl.w * frac), sl.centery), 8)
                try:
                    shown = f"{float(val):.2f}"
                except (TypeError, ValueError):
                    shown = "?"
                screen.blit(val_font.render(shown, True, (220, 220, 100)), (sl.x - 52, iy + (_ITEM_H - 20) // 2))
            elif kind == "action":
                r = rects["action"]
                pygame.draw.rect(screen, (70, 70, 130) if focused else (50, 50, 100), r, border_radius=8)
                blit_center(screen, font(16).render(d.get("btn_label", "…"), True, (255, 255, 255)), r.center)
            elif kind == "key":
                r = rects["key"]
                waiting = capturing == key
                pygame.draw.rect(screen, (150, 110, 40) if waiting else ((70, 70, 130) if focused else (50, 50, 100)),
                                 r, border_radius=8)
                label = t("settings.press_key") if waiting else str(val).upper()
                blit_center(screen, font(16).render(label, True, (255, 255, 255)), r.center)
            if focused and rects:
                draw_focus(screen, union_rect(rects.values()).inflate(6, 4), radius=10)
        screen.set_clip(None)

        if total_h > area_h:
            sb_h = max(30, int(area_h * area_h / total_h))
            sb_y = top + int(scroll_offset / total_h * area_h)
            pygame.draw.rect(screen, (100, 100, 140), (box_rect.right - 10, sb_y, 6, sb_h), border_radius=3)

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
                elif key == pygame.K_PAGEUP:
                    move(-6)
                elif key == pygame.K_PAGEDOWN:
                    move(6)
                elif key == pygame.K_HOME:
                    focus = focusable[0]
                    reveal(focus)
                elif key == pygame.K_END:
                    focus = -2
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
            if event.type == pygame.MOUSEWHEEL:
                scroll_offset = max(0, min(max_scroll, scroll_offset - event.y * _ITEM_H * 2))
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
            if not list_rect.collidepoint(event.pos):
                continue
            for index, d, iy, h, item_rect in layout():
                kind = d["type"]
                if kind == "section" or iy + h < top or iy > bottom:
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
