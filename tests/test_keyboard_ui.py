"""Every menu must be fully usable with the keyboard. Key events are queued before each blocking call."""

import asyncio
import os
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from game import display, fonts, menus, namecheck, pygame_ui, settings
from tests.helpers import temp_data_dir


def press(*keys, mod=0):
    for key in keys:
        if isinstance(key, str):
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=ord(key), mod=0, unicode=key))
        else:
            pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=key, mod=mod, unicode=""))


class UiTestCase(unittest.TestCase):
    def setUp(self):
        temp_data_dir()
        settings._cache = None
        pygame.init()
        fonts.clear()  # an earlier test may have called pygame.quit(), which invalidates cached fonts
        display.init(scale=1.0)
        pygame.event.clear()
        pygame.key.set_repeat()

    def tearDown(self):
        if pygame.get_init():
            pygame.event.clear()


class OverlayKeyboardTests(UiTestCase):
    def overlay(self, on_esc=None):
        buttons = [menus.button(label, pygame_ui.BTN_BLUE, lambda v=label: v) for label in ("a", "b", "c")]
        return asyncio.run(menus.run_overlay("T", [], buttons, on_esc=on_esc))

    def test_enter_activates_the_highlighted_button_which_starts_on_the_first(self):
        press(pygame.K_RETURN)
        self.assertEqual(self.overlay(), "a")

    def test_arrows_tab_home_end_move_and_wrap(self):
        for keys, expected in (((pygame.K_DOWN, pygame.K_DOWN), "c"), ((pygame.K_DOWN,), "b"), ((pygame.K_UP,), "c"),
                               ((pygame.K_RIGHT,), "b"), ((pygame.K_LEFT,), "c"), ((pygame.K_TAB,), "b"),
                               ((pygame.K_END,), "c"), ((pygame.K_END, pygame.K_HOME), "a"),
                               ((pygame.K_DOWN,) * 4, "b")):
            press(*keys, pygame.K_RETURN)
            self.assertEqual(self.overlay(), expected, keys)

    def test_shift_tab_goes_backwards(self):
        press(pygame.K_TAB, mod=pygame.KMOD_SHIFT)
        press(pygame.K_RETURN)
        self.assertEqual(self.overlay(), "c")

    def test_escape_runs_the_escape_action(self):
        press(pygame.K_ESCAPE)
        self.assertEqual(self.overlay(on_esc=lambda: "escaped"), "escaped")

    def test_space_does_not_activate_so_mashing_the_jump_key_cannot_restart_the_game(self):
        press(pygame.K_SPACE, pygame.K_SPACE, pygame.K_RETURN)
        self.assertEqual(self.overlay(), "a")  # only Enter fired


class ListKeyboardTests(UiTestCase):
    ROWS = [("1", "x"), ("2", "y"), ("3", "z")]
    COLS = [("N", 0.5), ("S", 0.5)]
    BUTTONS = [{"label": "Watch", "value": "watch"}, {"label": "Race", "value": "race"}]

    def run_list(self, rows=None, buttons=None, footer=None):
        return asyncio.run(pygame_ui.draw_scrollable_list("T", self.ROWS if rows is None else rows, self.COLS,
                                              action_buttons_per_row=buttons, footer_buttons=footer))

    def test_pick_row_and_button_with_arrows(self):
        press(pygame.K_DOWN, pygame.K_RIGHT, pygame.K_RETURN)
        self.assertEqual(self.run_list(buttons=self.BUTTONS), (1, "race"))
        press(pygame.K_RETURN)
        self.assertEqual(self.run_list(buttons=self.BUTTONS), (0, "watch"))
        press(pygame.K_END, pygame.K_RETURN)
        self.assertEqual(self.run_list(buttons=self.BUTTONS), (2, "watch"))
        press(pygame.K_RIGHT, pygame.K_LEFT, pygame.K_LEFT, pygame.K_RETURN)
        self.assertEqual(self.run_list(buttons=self.BUTTONS), (0, "watch"))

    def test_long_lists_page_and_jump(self):
        rows = [(str(i), "r") for i in range(60)]
        press(pygame.K_END, pygame.K_RETURN)
        self.assertEqual(self.run_list(rows=rows, buttons=self.BUTTONS), (59, "watch"))
        press(pygame.K_PAGEDOWN, pygame.K_PAGEDOWN, pygame.K_HOME, pygame.K_PAGEDOWN, pygame.K_RETURN)
        row, _ = self.run_list(rows=rows, buttons=self.BUTTONS)
        self.assertTrue(0 < row < 59)

    def test_down_past_the_last_row_reaches_the_footer_and_enter_activates_it(self):
        footer = [{"label": "Next", "value": "next"}]
        press(pygame.K_DOWN, pygame.K_DOWN, pygame.K_DOWN, pygame.K_RETURN)
        self.assertEqual(self.run_list(footer=footer), ("footer", "next"))
        press(pygame.K_DOWN, pygame.K_DOWN, pygame.K_DOWN, pygame.K_RIGHT, pygame.K_RETURN)  # onto Close
        self.assertIsNone(self.run_list(footer=footer))
        press(pygame.K_TAB, pygame.K_RETURN)  # Tab jumps straight to the footer
        self.assertEqual(self.run_list(footer=footer), ("footer", "next"))
        press(pygame.K_TAB, pygame.K_UP, pygame.K_TAB, pygame.K_RETURN)  # Up returns to the rows, Tab to the footer again
        self.assertEqual(self.run_list(footer=footer), ("footer", "next"))
        press(pygame.K_TAB, pygame.K_UP, pygame.K_RETURN, pygame.K_ESCAPE)  # Enter on a plain row does nothing; Esc closes
        self.assertIsNone(self.run_list(footer=footer))

    def test_empty_list_still_has_keyboard_focus_on_the_footer(self):
        footer = [{"label": "Online", "value": "public"}]
        press(pygame.K_RETURN)
        self.assertEqual(self.run_list(rows=[], footer=footer), ("footer", "public"))
        press(pygame.K_ESCAPE)
        self.assertIsNone(self.run_list(rows=[], footer=footer))


class SettingsKeyboardTests(UiTestCase):
    def setUp(self):
        super().setUp()
        self.calls = []
        self.defs = [
            {"type": "section", "label": "S1"},
            {"type": "bool", "key": "flag", "label": "Flag"},
            {"type": "select", "key": "mode", "label": "Mode", "options": ["x", "y", "z"]},
            {"type": "section", "label": "S2"},
            {"type": "int", "key": "num", "label": "Num", "min": 0, "max": 5, "step": 1, "default": 2},
            {"type": "slider", "key": "vol", "label": "Vol", "min": 0.0, "max": 1.0},
            {"type": "action", "label": "Act", "btn_label": "Go", "action": lambda: self.calls.append("act")},
            {"type": "key", "key": "jump", "label": "Jump"},
        ]
        self.values = {"flag": "False", "mode": "x", "num": "2", "vol": "0.5", "jump": "space"}

    def run_screen(self):
        return asyncio.run(pygame_ui.draw_settings_screen(self.defs, self.values))

    def test_left_right_change_values_and_arrows_skip_section_headings(self):
        press(pygame.K_RIGHT)                                # focus starts on the first real row (the switch)
        press(pygame.K_DOWN, pygame.K_RIGHT, pygame.K_RIGHT)  # select: x -> y -> z
        press(pygame.K_DOWN, pygame.K_RIGHT, pygame.K_RIGHT, pygame.K_LEFT)  # int 2 -> 3 -> 4 -> 3
        press(pygame.K_DOWN, pygame.K_RIGHT)                  # slider +5%
        press(pygame.K_ESCAPE)
        self.run_screen()
        self.assertEqual(self.values["flag"], "True")
        self.assertEqual(self.values["mode"], "z")
        self.assertEqual(self.values["num"], "3")
        self.assertAlmostEqual(float(self.values["vol"]), 0.55)

    def test_values_stay_within_their_limits_and_selects_wrap(self):
        press(pygame.K_DOWN, pygame.K_LEFT)                   # select wraps x -> z
        press(pygame.K_DOWN, *([pygame.K_RIGHT] * 9))         # int clamps at max 5
        press(pygame.K_ESCAPE)
        self.run_screen()
        self.assertEqual(self.values["mode"], "z")
        self.assertEqual(self.values["num"], "5")

    def test_enter_toggles_runs_actions_and_captures_a_key(self):
        press(pygame.K_RETURN)                                # bool toggled by Enter
        press(pygame.K_DOWN, pygame.K_DOWN, pygame.K_DOWN, pygame.K_DOWN, pygame.K_RETURN)  # action row
        press(pygame.K_DOWN, pygame.K_RETURN, pygame.K_q)     # key row: Enter starts capture, Q is the new key
        press(pygame.K_ESCAPE)
        self.run_screen()
        self.assertEqual(self.values["flag"], "True")
        self.assertEqual(self.calls, ["act"])
        self.assertEqual(self.values["jump"], "q")

    def test_escape_cancels_key_capture_and_end_selects_close(self):
        press(*([pygame.K_DOWN] * 6), pygame.K_RETURN, pygame.K_ESCAPE)  # capture started then cancelled
        press(pygame.K_END, pygame.K_RETURN)                              # End -> Close button -> Enter closes
        self.run_screen()
        self.assertEqual(self.values["jump"], "space")


class SettingsCategoryTests(UiTestCase):
    """Every ``section`` row is a category: a sidebar on the left, the rows of the selected one on the right."""

    def setUp(self):
        super().setUp()
        self.defs = [
            {"type": "section", "label": "S1"},
            {"type": "bool", "key": "flag", "label": "Flag"},
            {"type": "info", "label": "Version", "value": "v1"},
            {"type": "section", "label": "S2"},
            {"type": "int", "key": "num", "label": "Num", "min": 0, "max": 5, "step": 1, "default": 2},
            {"type": "bool", "key": "other", "label": "Other"},
        ]
        self.values = {"flag": "False", "num": "2", "other": "False"}

    def run_screen(self, defs=None):
        return asyncio.run(pygame_ui.draw_settings_screen(defs or self.defs, self.values))

    def test_page_down_and_page_up_switch_category(self):
        press(pygame.K_PAGEDOWN, pygame.K_RIGHT)          # S2: focus lands on its first row
        press(pygame.K_PAGEUP, pygame.K_RIGHT)            # back to S1
        press(pygame.K_PAGEUP, pygame.K_DOWN, pygame.K_RIGHT)  # wraps round to S2 (first row is the int, then the bool)
        press(pygame.K_ESCAPE)
        self.run_screen()
        self.assertEqual(self.values["num"], "3")
        self.assertEqual(self.values["flag"], "True")
        self.assertEqual(self.values["other"], "True")

    def test_down_carries_on_into_the_next_category_and_skips_read_only_rows(self):
        press(pygame.K_DOWN, pygame.K_RIGHT)              # the info row is skipped: Flag -> Num
        press(pygame.K_ESCAPE)
        self.run_screen()
        self.assertEqual(self.values["num"], "3")
        self.assertEqual(self.values["flag"], "False")

    def test_up_from_the_first_row_of_a_category_goes_back_to_the_previous_one(self):
        press(pygame.K_PAGEDOWN, pygame.K_UP, pygame.K_RIGHT)
        press(pygame.K_ESCAPE)
        self.run_screen()
        self.assertEqual(self.values["flag"], "True")

    def test_clicking_a_category_shows_its_rows(self):
        # 800x600 canvas: the dialog is 760x560 at (20, 20); the second category button is at x 36.., y 134..178
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=(100, 156), button=1))
        press(pygame.K_RIGHT, pygame.K_ESCAPE)
        self.run_screen()
        self.assertEqual(self.values["num"], "3")

    def test_clicking_a_switch_in_the_selected_category(self):
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=(100, 156), button=1))
        pygame.event.post(pygame.event.Event(pygame.MOUSEBUTTONDOWN, pos=(100, 156), button=1))  # same category again
        press(pygame.K_DOWN, pygame.K_RETURN, pygame.K_ESCAPE)
        self.run_screen()
        self.assertEqual(self.values["other"], "True")

    def test_rows_before_any_section_still_work(self):
        press(pygame.K_RETURN, pygame.K_ESCAPE)
        self.run_screen([{"type": "bool", "key": "flag", "label": "Flag"}])
        self.assertEqual(self.values["flag"], "True")

    def test_a_category_without_focusable_rows_does_not_crash(self):
        defs = [{"type": "section", "label": "About"}, {"type": "info", "label": "Version", "value": "v1"}]
        press(pygame.K_RETURN)  # nothing to focus: Enter must not crash
        press(pygame.K_END, pygame.K_RETURN)
        self.run_screen(defs)

    def test_a_tall_category_scrolls_to_keep_the_focused_row_visible(self):
        defs = [{"type": "section", "label": "Big"}] + [
            {"type": "bool", "key": f"k{i}", "label": f"Row {i}"} for i in range(30)]
        values = {f"k{i}": "False" for i in range(30)}
        press(*([pygame.K_DOWN] * 29), pygame.K_RETURN, pygame.K_ESCAPE)
        asyncio.run(pygame_ui.draw_settings_screen(defs, values))
        self.assertEqual(values["k29"], "True")
        self.assertEqual(sum(v == "True" for v in values.values()), 1)


class RealSettingsScreenTests(UiTestCase):
    """The actual settings dialog (every category, both languages) draws and closes without errors."""

    def test_every_category_can_be_shown_in_both_languages(self):
        from unittest import mock

        from game import i18n, options
        from shared import updater

        for language in ("en", "sr"):
            settings.set_value("language", language)
            i18n.set_language(language)
            with mock.patch.object(updater, "can_self_update", return_value=True):
                press(*([pygame.K_PAGEDOWN] * 8), pygame.K_ESCAPE)
                asyncio.run(options.start())
        self.assertEqual(settings.get("language"), "sr")
        i18n.set_language("en")


class NameScreenKeyboardTests(UiTestCase):
    def test_type_a_name_and_press_enter(self):
        press("B", "o", "b", pygame.K_RETURN)
        self.assertEqual(asyncio.run(namecheck.getname()), "Bob")
        self.assertEqual(settings.get("name"), "Bob")

    def test_tab_reaches_remember_me_and_space_toggles_it(self):
        press("A", pygame.K_TAB, pygame.K_TAB, pygame.K_SPACE)  # name -> online -> remember, then toggle
        press(pygame.K_DOWN, pygame.K_RETURN)                    # -> Save, confirm
        self.assertEqual(asyncio.run(namecheck.getname()), "A")
        self.assertTrue(settings.get("remember_name"))

    def test_exit_button_is_reachable_by_keyboard(self):
        press(pygame.K_UP, pygame.K_RETURN)  # Up from the first field wraps to Exit
        with self.assertRaises(SystemExit):
            asyncio.run(namecheck.getname())


if __name__ == "__main__":
    unittest.main()
