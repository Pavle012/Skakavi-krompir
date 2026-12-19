"""Replay storage (JSON) and the replay picker.

A replay is ``{"version": 2, "seed", "config", "inputs", "steps", "score", ...}``
where ``inputs`` lists the simulation steps (60 per second) on which the player
jumped.  Replays from older game versions used a different physics model and
cannot be played back any more; they are ignored.
"""

import json
import os
import time
from typing import Optional

from game import pygame_ui, sim
from game.i18n import t
from shared import dependencies, web

VERSION = 2


def get_replays_dir() -> str:
    path = os.path.join(dependencies.get_user_data_dir(), "replays")
    os.makedirs(path, exist_ok=True)
    return path


def build(cfg: sim.RunConfig, inputs: list[int], steps: int, score: int, name: str,
          day: Optional[str] = None) -> dict:
    return {
        "version": VERSION,
        "seed": cfg.seed,
        "config": cfg.to_dict(),
        "inputs": list(inputs),
        "steps": steps,
        "score": score,
        "name": name,
        "day": day,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def save(data: dict, filename: Optional[str] = None) -> str:
    filename = filename or f"replay_{time.strftime('%Y%m%d-%H%M%S')}_{data.get('score', 0)}.json"
    path = os.path.join(get_replays_dir(), filename)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    return filename


def is_valid(data: object) -> bool:
    return (
        isinstance(data, dict) and data.get("version") == VERSION
        and isinstance(data.get("inputs"), list) and isinstance(data.get("config"), dict)
        and isinstance(data.get("seed"), int)
    )


def config_of(data: dict) -> sim.RunConfig:
    return sim.RunConfig.from_dict(data["config"], seed=data["seed"])


def list_replays() -> tuple[list[dict], int]:
    """Playable replays (newest first) and how many incompatible ones were skipped."""
    found, skipped = [], 0
    directory = get_replays_dir()
    for filename in os.listdir(directory):
        if not filename.endswith(".json"):
            continue
        try:
            with open(os.path.join(directory, filename), encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            skipped += 1
            continue
        if not is_valid(data):
            skipped += 1
            continue
        found.append({"filename": filename, "name": data.get("name", "?"), "score": data.get("score", 0),
                      "timestamp": data.get("timestamp", ""), "data": data})
    found.sort(key=lambda r: r["timestamp"], reverse=True)
    return found, skipped


def best_for_day(day: str) -> Optional[dict]:
    """Your best saved replay for a daily seed (used as the race ghost)."""
    path = os.path.join(get_replays_dir(), f"best_daily_{day}.json")
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        return data if is_valid(data) else None
    except (OSError, ValueError):
        return None


def save_best_for_day(data: dict, day: str) -> None:
    current = best_for_day(day)
    if current is None or data.get("score", 0) > current.get("score", 0):
        save(data, f"best_daily_{day}.json")


def _copy_to_clipboard(text: str) -> bool:
    """Copy text to the clipboard using whatever is available; False if nothing worked."""
    if web.IS_WEB:
        web.copy_text(text)
        return True
    try:
        import pyperclip
        pyperclip.copy(text)
        return True
    except Exception:
        pass
    import subprocess
    for cmd in (["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"], ["wl-copy"]):
        try:
            if subprocess.run(cmd, input=text.encode(), capture_output=True).returncode == 0:
                return True
        except OSError:
            continue
    return False


copy_to_clipboard = _copy_to_clipboard  # also used by the lobby's "copy invite link"


async def start() -> Optional[tuple[str, dict]]:
    """Replay picker. Returns ``("watch" | "race", replay_data)`` or ``None``."""
    replays_list, skipped = list_replays()
    rows = [(str(r["score"]), r["name"], r["timestamp"]) for r in replays_list]
    columns = [(t("scores.col_score"), 0.20), (t("scores.col_name"), 0.30), (t("replays.col_time"), 0.50)]
    action_buttons = [
        {"label": t("replays.watch"), "color": (46, 160, 80), "hover": (36, 130, 60), "value": "watch"},
        {"label": t("replays.race"), "color": (200, 120, 30), "hover": (170, 100, 20), "value": "race"},
        {"label": t("replays.copy"), "color": (52, 80, 160), "hover": (40, 60, 130), "value": "copy"},
    ]
    extra = [] if replays_list else [t("replays.none")]
    if skipped:
        extra.append(t("replays.skipped", count=skipped))

    while True:
        result = await pygame_ui.draw_scrollable_list(
            title=t("replays.title"), rows=rows, columns=columns,
            action_buttons_per_row=action_buttons if replays_list else [], extra_info=extra,
        )
        if result is None:
            return None
        row_idx, value = result
        replay = replays_list[row_idx]
        if value in ("watch", "race"):
            return value, replay["data"]
        if value == "copy":
            _copy_to_clipboard(json.dumps(replay["data"]))
