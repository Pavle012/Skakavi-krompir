"""Achievements and lifetime statistics."""

import json
import os

from game import pygame_ui
from game.i18n import t
from shared import dependencies

# id -> (stat, target)
DEFINITIONS = {
    "first_steps": ("high_score", 10),
    "master": ("high_score", 50),
    "legend": ("high_score", 100),
    "collector": ("total_powerups", 50),
    "survivor": ("powerups_in_run", 5),
    "persistent": ("total_games", 100),
    "zen_master": ("zen_high_score", 100),
}

DEFAULT_STATS = {
    "high_score": 0, "total_powerups": 0, "total_games": 0,
    "zen_high_score": 0, "total_time_played": 0, "powerups_in_run": 0,
}


class AchievementManager:
    def __init__(self):
        data_dir = dependencies.get_user_data_dir()
        self.achievements_file = os.path.join(data_dir, "achievements.json")
        self.stats_file = os.path.join(data_dir, "stats.json")
        self.achievements = self._load(self.achievements_file, {"unlocked": []}).get("unlocked", [])
        self.stats = {**DEFAULT_STATS, **self._load(self.stats_file, {})}
        self.pending: list[str] = []  # titles unlocked since the last pop_unlocked()

    @staticmethod
    def _load(path, default):
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else default
        except (OSError, ValueError):
            return default

    def _save(self):
        with open(self.achievements_file, "w", encoding="utf-8") as fh:
            json.dump({"unlocked": self.achievements}, fh)
        with open(self.stats_file, "w", encoding="utf-8") as fh:
            json.dump(self.stats, fh)

    def update_stat(self, stat_name, value, incremental=True):
        if incremental:
            self.stats[stat_name] = self.stats.get(stat_name, 0) + value
        else:
            self.stats[stat_name] = max(self.stats.get(stat_name, 0), value)
        self.check_achievements()
        self._save()

    def check_achievements(self):
        for ach_id, (stat, target) in DEFINITIONS.items():
            if ach_id not in self.achievements and self.stats.get(stat, 0) >= target:
                self.achievements.append(ach_id)
                self.pending.append(t(f"ach.{ach_id}.title"))

    def pop_unlocked(self) -> list[str]:
        out, self.pending = self.pending, []
        return out

    def get_unlocked_count(self):
        return len(self.achievements)

    def get_total_count(self):
        return len(DEFINITIONS)


def show_achievements_gui():
    manager = AchievementManager()
    rows = []
    for ach_id, (stat, target) in DEFINITIONS.items():
        unlocked = ach_id in manager.achievements
        status = t("ach.unlocked") if unlocked else f"{min(manager.stats.get(stat, 0), target)}/{target}"
        rows.append((t(f"ach.{ach_id}.title"), t(f"ach.{ach_id}.desc"), status))
    columns = [(t("ach.col_achievement"), 0.30), (t("ach.col_description"), 0.45), (t("ach.col_progress"), 0.25)]
    pygame_ui.draw_scrollable_list(
        title=t("menu.achievements"), rows=rows, columns=columns,
        extra_info=[t("ach.count", unlocked=manager.get_unlocked_count(), total=manager.get_total_count())],
    )
