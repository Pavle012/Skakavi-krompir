"""Typed, validated settings stored as JSON in the user data directory.

The old ``settings.txt`` (``key=value`` lines) is migrated automatically on the
first run and kept as ``settings.txt.migrated`` for reference.
"""

import json
import os
from typing import Any

from game import sim
from shared import dependencies

FILENAME = "settings.json"
LEGACY_FILENAME = "settings.txt"

LANGUAGES = ("en", "sr")
SCALE_CHOICES = (0.0, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0)  # render scale; 0.0 = fit window
MAX_NAME_LEN = 24

# key -> (type, default, min, max, choices)
SCHEMA: dict[str, tuple] = {
    "name": (str, "", None, None, None),
    "remember_name": (bool, False, None, None, None),
    "language": (str, "en", None, None, LANGUAGES),
    "difficulty": (str, "Normal", None, None, tuple(sim.DIFFICULTIES)),
    "game_mode": (str, "Classic", None, None, sim.GAME_MODES),
    "max_fps": (int, 60, 10, 240, None),
    "effects": (str, "full", None, None, ("full", "low")),
    "show_fps": (bool, False, None, None, None),
    "fullscreen": (bool, False, None, None, None),
    "ui_scale": (float, 1.0, 0.0, 4.0, SCALE_CHOICES),
    "sharp": (bool, True, None, None, None),  # browser only: draw at the real pixel size instead of a stretched canvas
    "auto_pause": (bool, True, None, None, None),
    "volume": (float, 0.5, 0.0, 1.0, None),
    "muted": (bool, False, None, None, None),
    "discord_rich_presence": (bool, True, None, None, None),
    "check_updates": (bool, True, None, None, None),  # look for a newer release at launch (compiled desktop builds)
    "skipped_update": (str, "", None, None, None),  # release tag the player chose "Skip this version" for
    "key_jump": (str, "space", None, None, None),
    "key_pause": (str, "escape", None, None, None),
}

DEFAULTS: dict[str, Any] = {k: v[1] for k, v in SCHEMA.items()}

_LEGACY_KEYS = {
    "maxFps": "max_fps",
    "rememberName": "remember_name",
    "name": "name",
    "difficulty": "difficulty",
    "game_mode": "game_mode",
    "volume": "volume",
    "muted": "muted",
    "discord_rich_presence": "discord_rich_presence",
}

_cache: dict[str, Any] | None = None


def coerce(key: str, value: Any) -> Any:
    """Convert ``value`` to the type of ``key`` and clamp it; fall back to the default."""
    if key not in SCHEMA:
        raise KeyError(key)
    typ, default, lo, hi, choices = SCHEMA[key]
    try:
        if typ is bool:
            if isinstance(value, str):
                value = value.strip().lower() in ("true", "1", "yes", "on")
            else:
                value = bool(value)
        elif typ is int:
            value = int(float(value))
        elif typ is float:
            value = float(value)
        else:
            value = str(value)
    except (TypeError, ValueError):
        return default
    if typ in (int, float):
        if value != value or value in (float("inf"), float("-inf")):
            return default
        if lo is not None:
            value = max(lo, value)
        if hi is not None:
            value = min(hi, value)
        if typ is float:
            value = round(value, 3)
    if typ is str:
        value = value.strip()
        if key == "name":
            value = value[:MAX_NAME_LEN]
    if choices is not None and value not in choices:
        return default
    return value


def validate(raw: dict[str, Any]) -> dict[str, Any]:
    """Merge ``raw`` over the defaults, dropping unknown keys and bad values."""
    values = dict(DEFAULTS)
    for key in SCHEMA:
        if key in raw:
            values[key] = coerce(key, raw[key])
    return values


def _path(name: str = FILENAME) -> str:
    return os.path.join(dependencies.get_user_data_dir(), name)


def _read_legacy() -> dict[str, Any]:
    path = _path(LEGACY_FILENAME)
    raw: dict[str, str] = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if "=" in line:
                    k, v = line.strip().split("=", 1)
                    raw[k] = v
    except OSError:
        return {}

    migrated = {_LEGACY_KEYS[k]: v for k, v in raw.items() if k in _LEGACY_KEYS}
    try:
        os.replace(path, path + ".migrated")
    except OSError:
        pass
    return migrated


def load(force: bool = False) -> dict[str, Any]:
    """Return the validated settings (cached; pass ``force`` to re-read the file)."""
    global _cache
    if _cache is not None and not force:
        return _cache
    raw: dict[str, Any] = {}
    path = _path()
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
            if isinstance(data, dict):
                raw = data
        except (OSError, ValueError) as exc:
            print(f"Could not read settings ({exc}); using defaults.")
    else:
        raw = _read_legacy()
    _cache = validate(raw)
    if not os.path.exists(path):
        save(_cache)
    return _cache


def save(values: dict[str, Any] | None = None) -> None:
    global _cache
    if values is not None:
        _cache = validate(values)
    path = _path()
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(_cache or DEFAULTS, fh, indent=2, sort_keys=True)
    os.replace(tmp, path)


def get(key: str) -> Any:
    return load()[key]


def set_value(key: str, value: Any) -> None:
    values = dict(load())
    values[key] = coerce(key, value)
    save(values)


def reset() -> None:
    """Restore the defaults (keeps scores, replays and everything else)."""
    save(dict(DEFAULTS))


# --- helpers for the string-based settings screen ---
def to_ui(values: dict[str, Any]) -> dict[str, str]:
    return {k: str(v) for k, v in values.items()}


def from_ui(strings: dict[str, str]) -> dict[str, Any]:
    return validate(strings)


def make_run_config(seed: int) -> sim.RunConfig:
    """Run configuration from the current settings (only mode and difficulty are configurable)."""
    s = load()
    return sim.RunConfig(seed=seed, difficulty=s["difficulty"], game_mode=s["game_mode"])
