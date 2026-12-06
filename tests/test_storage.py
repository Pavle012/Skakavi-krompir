import json
import os
import unittest

from game import records, replays, settings, sim
from shared import dependencies
from tests.helpers import temp_data_dir


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.dir = temp_data_dir()
        settings._cache = None

    def test_defaults_are_written_and_valid(self):
        s = settings.load(force=True)
        self.assertEqual(s, settings.DEFAULTS)
        self.assertTrue(os.path.exists(os.path.join(self.dir, "settings.json")))

    def test_bad_values_fall_back(self):
        with open(os.path.join(self.dir, "settings.json"), "w") as fh:
            json.dump({"max_fps": "abc", "difficulty": "Insane", "volume": 7, "bogus": 1, "name": "x" * 99}, fh)
        s = settings.load(force=True)
        self.assertEqual(s["max_fps"], 60)
        self.assertEqual(s["difficulty"], "Normal")
        self.assertEqual(s["volume"], 1.0)
        self.assertNotIn("bogus", s)
        self.assertEqual(len(s["name"]), settings.MAX_NAME_LEN)

    def test_legacy_txt_is_migrated_once(self):
        with open(os.path.join(self.dir, "settings.txt"), "w") as fh:
            fh.write("scrollPixelsPerFrame=8\njumpVelocity=8\nspeed_increase=0.03\nname=Pavle\nrememberName=True\n")
        s = settings.load(force=True)
        self.assertEqual(s["name"], "Pavle")
        self.assertTrue(s["remember_name"])
        self.assertTrue(os.path.exists(os.path.join(self.dir, "settings.txt.migrated")))

    def test_physics_are_not_settings(self):
        for key in ("base_speed", "jump_velocity", "speed_increase", "vsync"):
            self.assertNotIn(key, settings.SCHEMA)
        with open(os.path.join(self.dir, "settings.json"), "w") as fh:
            json.dump({"jump_velocity": 30, "game_mode": "Zen"}, fh)
        s = settings.load(force=True)
        self.assertNotIn("jump_velocity", s)
        self.assertEqual(s["game_mode"], "Classic")
        self.assertEqual(settings.make_run_config(1).to_dict(), sim.RunConfig.standard(1).to_dict())

    def test_reset_only_touches_settings(self):
        records.add(10, "A")
        settings.set_value("max_fps", 144)
        settings.reset()
        self.assertEqual(settings.get("max_fps"), 60)
        self.assertEqual(records.best("Classic", "Normal"), 10)

    def test_ui_round_trip(self):
        ui = settings.to_ui(settings.load(force=True))
        self.assertEqual(settings.from_ui(ui), settings.DEFAULTS)


class RecordsTests(unittest.TestCase):
    def setUp(self):
        temp_data_dir()

    def test_best_per_category(self):
        records.add(10, "A", "Classic", "Normal")
        records.add(30, "A", "Classic", "Hard")
        records.add(20, "A", "Time Attack", "Normal")
        records.add(99, "A", "Classic", "Normal", daily="2026-12-05")
        self.assertEqual(records.best("Classic", "Normal"), 10)
        self.assertEqual(records.best("Classic", "Hard"), 30)
        self.assertEqual(records.best("Time Attack", "Normal"), 20)
        self.assertEqual(records.best("Classic", "Normal", "2026-12-05"), 99)
        self.assertEqual(records.best("Zen", "Normal"), 0)
        self.assertEqual(records.all_scores()[0]["score"], 99)

    def test_legacy_scores_txt_is_imported(self):
        path = os.path.join(dependencies.get_user_data_dir(), "scores.txt")
        with open(path, "w") as fh:
            fh.write("[12, 'Old', '2025-01-01 10:00']\nnot a valid line\n[7, 'Old2', '2025-01-02 10:00']\n")
        self.assertEqual(records.best("Classic", "Normal"), 12)
        self.assertEqual(len(records.all_scores()), 2)
        self.assertTrue(os.path.exists(path + ".migrated"))


class ReplayTests(unittest.TestCase):
    def setUp(self):
        temp_data_dir()

    def test_save_list_and_reject_legacy(self):
        cfg = sim.RunConfig.standard(5)
        data = replays.build(cfg, [1, 30, 60], 200, 3, "Tester")
        replays.save(data)
        legacy = os.path.join(replays.get_replays_dir(), "old.json")
        with open(legacy, "w") as fh:
            json.dump({"seed": 1, "frames": []}, fh)
        found, skipped = replays.list_replays()
        self.assertEqual(len(found), 1)
        self.assertEqual(skipped, 1)
        self.assertEqual(replays.config_of(found[0]["data"]).seed, 5)

    def test_best_daily_keeps_the_higher_score(self):
        cfg = sim.RunConfig.standard(sim.daily_seed("2026-12-05"))
        replays.save_best_for_day(replays.build(cfg, [], 10, 5, "A", "2026-12-05"), "2026-12-05")
        replays.save_best_for_day(replays.build(cfg, [], 10, 3, "A", "2026-12-05"), "2026-12-05")
        self.assertEqual(replays.best_for_day("2026-12-05")["score"], 5)


if __name__ == "__main__":
    unittest.main()
