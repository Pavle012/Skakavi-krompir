import asyncio
import sys
import unittest
from unittest import mock

import pygame

from game import display, filedialog, fonts, pygame_ui

TYPES = (("PNG files", "*.png"), ("*", "*.*"))


def which_all(name):
    return "/usr/bin/" + name


class NativeCommandTests(unittest.TestCase):
    def test_kde_prefers_kdialog(self):
        cmd = filedialog.native_command("T", TYPES, {"XDG_CURRENT_DESKTOP": "KDE"}, "linux", which_all)
        self.assertEqual(cmd[0], "/usr/bin/kdialog")
        self.assertEqual(cmd[-1], "PNG files (*.png)\nAll files (*)")

    def test_other_desktops_prefer_zenity(self):
        cmd = filedialog.native_command("T", TYPES, {"XDG_CURRENT_DESKTOP": "GNOME"}, "linux", which_all)
        self.assertEqual(cmd[0], "/usr/bin/zenity")
        self.assertIn("--file-filter=PNG files | *.png", cmd)

    def test_none_outside_linux_or_without_tools(self):
        self.assertIsNone(filedialog.native_command("T", TYPES, {}, "win32", which_all))
        self.assertIsNone(filedialog.native_command("T", TYPES, {}, "linux", lambda _name: None))


class PickFileTests(unittest.TestCase):
    def setUp(self):
        pygame.init()
        fonts.clear()
        display.init()

    def tearDown(self):
        pygame.quit()

    def pick(self, script):
        with mock.patch.object(filedialog, "native_command", return_value=[sys.executable, "-c", script]):
            return asyncio.run(pygame_ui.pick_file("T", TYPES))

    def test_returns_the_chosen_path(self):
        self.assertEqual(self.pick("import time; time.sleep(0.1); print('/tmp/a b.png')"), "/tmp/a b.png")

    def test_cancelled_dialog_gives_nothing(self):
        self.assertEqual(self.pick("raise SystemExit(1)"), "")

    def test_escape_closes_a_dialog_that_is_still_open(self):
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0))
        self.assertEqual(self.pick("import time; time.sleep(60)"), "")


if __name__ == "__main__":
    unittest.main()
