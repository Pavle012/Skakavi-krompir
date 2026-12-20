"""The update prompts: the launch check, the Update / Later / Skip dialog, installing and the manual check."""

import asyncio
import os
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from game import app, display, fonts, i18n, options, pygame_ui, settings, updates
from shared import updater
from tests.helpers import temp_data_dir

NEW = updater.Release("v3.6.0", ())


class UpdatesTestCase(unittest.TestCase):
    def setUp(self):
        temp_data_dir()
        settings._cache = None
        i18n.set_language("en")
        updates._offer = None
        self.addCleanup(setattr, updates, "_offer", None)
        self.shown = []  # (title, lines) of every message()
        self.overlays = []  # (title, lines, [button labels]) of every run_overlay()

        async def message(title, lines, ok_label=None, error=False):
            self.shown.append((title, lines, error))

        async def run_overlay(title, lines, buttons, **kwargs):
            self.overlays.append((title, lines, [b[0] for b in buttons]))
            return "later"

        async def run(func, *args, message=None):  # the loading screen, without the thread
            return func(*args)

        for target, name, fake in ((updates.menus, "message", message), (updates.menus, "run_overlay", run_overlay),
                                   (updates.loading, "run", run)):
            patcher = mock.patch.object(target, name, fake)
            patcher.start()
            self.addCleanup(patcher.stop)


class LaunchCheckTests(UpdatesTestCase):
    def test_a_newer_release_becomes_a_pending_offer_once(self):
        with mock.patch.object(updater, "check_for_update", return_value=NEW):
            updates._background_check("")
        self.assertTrue(updates.pending())
        self.assertEqual(updates.take_offer(), NEW)
        self.assertFalse(updates.pending())
        self.assertIsNone(updates.take_offer())

    def test_nothing_new_means_no_offer(self):
        with mock.patch.object(updater, "check_for_update", return_value=None):
            updates._background_check("")
        self.assertFalse(updates.pending())

    def test_a_skipped_version_is_not_offered_again(self):
        with mock.patch.object(updater, "check_for_update", return_value=NEW):
            updates._background_check("v3.6.0")
            self.assertFalse(updates.pending())
            updates._background_check("v3.5.9")  # an older skip does not cover a newer release
            self.assertTrue(updates.pending())

    def test_being_offline_is_silent(self):
        with mock.patch.object(updater, "check_for_update", side_effect=updater.UpdateError("check", "offline")):
            updates._background_check("")
        self.assertFalse(updates.pending())

    def test_the_check_only_runs_when_allowed(self):
        for can_update, enabled, expected in ((True, True, 1), (False, True, 0), (True, False, 0)):
            settings.set_value("check_updates", enabled)
            with mock.patch.object(updater, "can_self_update", return_value=can_update), \
                    mock.patch.object(updater, "cleanup_leftovers") as cleanup, \
                    mock.patch.object(updates.threading, "Thread") as thread:
                updates.start_background_check()
            self.assertEqual(thread.call_count, expected, (can_update, enabled))
            self.assertEqual(cleanup.call_count, 1 if can_update else 0, (can_update, enabled))

    def test_the_skipped_version_is_handed_to_the_check(self):
        settings.set_value("skipped_update", "v3.6.0")
        with mock.patch.object(updater, "can_self_update", return_value=True), \
                mock.patch.object(updater, "cleanup_leftovers"), \
                mock.patch.object(updates.threading, "Thread") as thread:
            updates.start_background_check()
        self.assertEqual(thread.call_args.kwargs["args"], ("v3.6.0",))
        thread.return_value.start.assert_called_once()


class PromptTests(UpdatesTestCase):
    def test_the_dialog_offers_update_later_and_skip(self):
        asyncio.run(updates.prompt(NEW))
        title, lines, labels = self.overlays[0]
        self.assertEqual(title, "Update available")
        self.assertIn("3.6.0", lines[0])
        self.assertEqual(labels, ["Update now", "Later", "Skip this version"])

    def test_a_manual_check_has_no_skip_button(self):
        asyncio.run(updates.prompt(NEW, allow_skip=False))
        self.assertEqual(self.overlays[0][2], ["Update now", "Later"])

    def test_a_password_prompt_is_announced(self):
        with mock.patch.object(updater, "current_executable", return_value="/usr/local/bin/game"), \
                mock.patch.object(updater, "needs_admin", return_value=True):
            asyncio.run(updates.prompt(NEW))
        self.assertEqual(len(self.overlays[0][1]), 2)

    def test_the_buttons_do_what_they_say(self):
        captured = {}

        async def run_overlay(title, lines, buttons, **kwargs):
            captured["buttons"] = buttons
            captured["esc"] = kwargs["on_esc"]
            return "later"

        installed = []

        async def install(release):
            installed.append(release)

        with mock.patch.object(updates.menus, "run_overlay", run_overlay), \
                mock.patch.object(updates, "install", install):
            asyncio.run(updates.prompt(NEW))
            update, later, skip = (b[3] for b in captured["buttons"])
            self.assertEqual(asyncio.run(update()), "failed")  # install returned, so it did not work
            self.assertEqual(installed, [NEW])
            self.assertEqual(later(), "later")
            self.assertEqual(captured["esc"](), "later")
            self.assertEqual(settings.get("skipped_update"), "")
            self.assertEqual(skip(), "skipped")
            self.assertEqual(settings.get("skipped_update"), "v3.6.0")


class InstallTests(UpdatesTestCase):
    def test_success_schedules_the_new_build_and_ends_the_game(self):
        scheduled = []
        with mock.patch.object(updater, "current_executable", return_value="/games/krompir"), \
                mock.patch.object(updater, "install") as install, \
                mock.patch.object(updater, "schedule_relaunch", lambda *a: scheduled.append(a)), \
                mock.patch.object(updates.sys, "argv", ["krompir", "--data-dir", "d"]):
            with self.assertRaises(SystemExit):
                asyncio.run(updates.install(NEW))
        self.assertEqual(install.call_args.args[:2], (NEW, "/games/krompir"))
        self.assertEqual(scheduled, [("/games/krompir", ["--data-dir", "d"])])
        self.assertEqual(self.shown, [])

    def test_failure_explains_why_and_returns(self):
        for code in updater.ERROR_CODES:
            self.shown.clear()
            with mock.patch.object(updater, "current_executable", return_value="/games/krompir"), \
                    mock.patch.object(updater, "install", side_effect=updater.UpdateError(code, "boom")), \
                    mock.patch.object(updater, "schedule_relaunch") as schedule:
                asyncio.run(updates.install(NEW))
            schedule.assert_not_called()
            title, lines, error = self.shown[0]
            self.assertEqual(title, "Update failed")
            self.assertTrue(error)
            self.assertNotIn("update.err_", lines[0], code)  # a real sentence, not a missing key
            self.assertIn(updater.RELEASES_PAGE, lines)

    def test_running_from_source_cannot_install(self):
        with mock.patch.object(updater, "current_executable", return_value=None), \
                mock.patch.object(updater, "install") as install:
            asyncio.run(updates.install(NEW))
        install.assert_not_called()
        self.assertEqual(self.shown[0][1][0], i18n.t("update.err_unsupported"))

    def test_the_progress_screen_shows_the_percentage(self):
        texts = []

        async def run(func, *args, message=None):
            func(*args)
            texts.append(message())

        def fake_install(release, target, progress=None):
            progress("download", 50, 200)

        with mock.patch.object(updates.loading, "run", run), \
                mock.patch.object(updater, "current_executable", return_value="/games/krompir"), \
                mock.patch.object(updater, "install", fake_install), \
                mock.patch.object(updater, "schedule_relaunch"):
            with self.assertRaises(SystemExit):
                asyncio.run(updates.install(NEW))
        self.assertEqual(texts, ["Downloading update… 25%"])


class ManualCheckTests(UpdatesTestCase):
    def test_up_to_date(self):
        with mock.patch.object(updater, "check_for_update", return_value=None):
            asyncio.run(updates.check_now())
        self.assertIn("latest version", self.shown[0][1][0])
        self.assertFalse(self.shown[0][2])

    def test_offline(self):
        with mock.patch.object(updater, "check_for_update", side_effect=updater.UpdateError("check", "offline")):
            asyncio.run(updates.check_now())
        self.assertTrue(self.shown[0][2])

    def test_a_newer_release_is_offered_even_if_it_was_skipped_before(self):
        settings.set_value("skipped_update", "v3.6.0")
        with mock.patch.object(updater, "check_for_update", return_value=NEW):
            asyncio.run(updates.check_now())
        self.assertEqual(self.overlays[0][2], ["Update now", "Later"])


class SettingsScreenTests(UpdatesTestCase):
    def defs_for(self, can_update):
        captured = {}

        async def fake_screen(defs, current):
            captured["defs"] = defs
            return current

        with mock.patch.object(pygame_ui, "draw_settings_screen", fake_screen), \
                mock.patch.object(updater, "can_self_update", return_value=can_update):
            asyncio.run(options.start())
        return captured["defs"]

    def test_settings_are_grouped_into_categories_ending_with_about(self):
        defs = self.defs_for(True)
        sections = [d["label"] for d in defs if d["type"] == "section"]
        self.assertEqual(sections, ["Gameplay", "Display", "Controls", "Audio", "General", "Custom Assets",
                                    "About & Updates"])
        self.assertEqual(defs[0]["type"], "section")
        for d in defs:
            self.assertIn(d["type"], ("section", "info", "bool", "select", "int", "float", "slider", "action", "key"))
            if d.get("key"):
                self.assertIn(d["key"], settings.SCHEMA)

    def test_about_shows_the_version_and_the_update_controls_of_a_compiled_build(self):
        about = self.defs_for(True)
        tail = about[next(i for i, d in enumerate(about) if d.get("label") == "About & Updates"):]
        self.assertEqual([d["type"] for d in tail], ["section", "info", "bool", "action"])
        self.assertTrue(tail[1]["value"].startswith("v"))
        self.assertEqual(tail[2]["key"], "check_updates")

    def test_from_source_and_in_the_browser_only_the_version_is_shown(self):
        defs = self.defs_for(False)
        tail = defs[next(i for i, d in enumerate(defs) if d.get("label") == "About & Updates"):]
        self.assertEqual([d["type"] for d in tail], ["section", "info"])

    def test_every_setting_is_still_reachable(self):
        keys = {d["key"] for d in self.defs_for(True) if d.get("key")}
        # sharp graphics is browser-only; the skipped version is bookkeeping, not a setting
        self.assertEqual(set(settings.SCHEMA) - keys - {"sharp", "skipped_update", "name", "remember_name"}, set())


class MainMenuTests(unittest.TestCase):
    """The real main menu asks about an update the launch check found, and about nothing else."""

    def setUp(self):
        temp_data_dir()
        settings._cache = None
        i18n.set_language("en")
        pygame.init()
        fonts.clear()
        display.init(scale=1.0)
        pygame.event.clear()
        updates._offer = None
        self.addCleanup(setattr, updates, "_offer", None)
        self.prompted = []

        async def prompt(release, allow_skip=True):
            self.prompted.append((release.tag, allow_skip))

        patcher = mock.patch.object(updates, "prompt", prompt)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.game = app.App()
        self.game._load_potato()

    def test_a_pending_update_is_offered_and_the_menu_reloads(self):
        updates._offer = updater.Release("v9.9.9", ())
        self.assertEqual(asyncio.run(self.game._main_menu_once()), "reload")
        self.assertEqual(self.prompted, [("v9.9.9", True)])
        self.assertFalse(updates.pending(), "it is only asked once")

    def test_without_an_update_the_menu_just_runs(self):
        pygame.event.post(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode=""))
        self.assertEqual(asyncio.run(self.game._main_menu_once()), "exit")
        self.assertEqual(self.prompted, [])


class SettingsDefaultsTests(UpdatesTestCase):
    def test_updates_are_checked_by_default_and_nothing_is_skipped(self):
        self.assertTrue(settings.get("check_updates"))
        self.assertEqual(settings.get("skipped_update"), "")

    def test_the_skipped_version_survives_the_settings_screen_round_trip(self):
        settings.set_value("skipped_update", "v3.6.0")
        values = settings.from_ui(settings.to_ui(settings.load(force=True)))
        self.assertEqual(values["skipped_update"], "v3.6.0")


if __name__ == "__main__":
    unittest.main()
