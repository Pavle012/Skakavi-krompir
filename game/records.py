"""Local score history (SQLite) and the personal bests derived from it."""

import ast
import collections
import contextlib
import datetime
import os
import sqlite3
from typing import Optional

from shared import dependencies

LEGACY_FILE = "scores.txt"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS scores (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    score INTEGER NOT NULL,
    name TEXT NOT NULL,
    played_at TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'Classic',
    difficulty TEXT NOT NULL DEFAULT 'Normal',
    daily TEXT
);
CREATE INDEX IF NOT EXISTS idx_scores_category ON scores (mode, difficulty, daily);
"""


def db_path() -> str:
    return os.path.join(dependencies.get_user_data_dir(), "scores.db")


@contextlib.contextmanager
def _connect():
    conn = sqlite3.connect(db_path())
    try:
        conn.executescript(_SCHEMA)
        _migrate_legacy(conn)
        yield conn
        conn.commit()
    finally:
        conn.close()


def _migrate_legacy(conn: sqlite3.Connection) -> None:
    """Import the old ``scores.txt`` (``[score, name, date]`` lines) once."""
    path = os.path.join(dependencies.get_user_data_dir(), LEGACY_FILE)
    if not os.path.exists(path):
        return
    rows = []
    with open(path, encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                score, name, played_at = ast.literal_eval(line.strip())
                rows.append((int(score), str(name), str(played_at)))
            except (ValueError, SyntaxError, TypeError):
                continue
    conn.executemany("INSERT INTO scores (score, name, played_at) VALUES (?, ?, ?)", rows)
    os.replace(path, path + ".migrated")


def add(score: int, name: str, mode: str = "Classic", difficulty: str = "Normal",
        daily: Optional[str] = None) -> None:
    played_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    with _connect() as conn:
        conn.execute(
            "INSERT INTO scores (score, name, played_at, mode, difficulty, daily) VALUES (?, ?, ?, ?, ?, ?)",
            (int(score), name, played_at, mode, difficulty, daily),
        )


def best(mode: str, difficulty: str, daily: Optional[str] = None) -> int:
    """Highest local score in a category (0 if none)."""
    with _connect() as conn:
        if daily:
            row = conn.execute("SELECT MAX(score) FROM scores WHERE daily = ?", (daily,)).fetchone()
        else:
            row = conn.execute(
                "SELECT MAX(score) FROM scores WHERE mode = ? AND difficulty = ? AND daily IS NULL",
                (mode, difficulty),
            ).fetchone()
    return int(row[0] or 0)


def all_scores() -> list[dict]:
    """Every local score, best first."""
    with _connect() as conn:
        rows = conn.execute(
            "SELECT score, name, played_at, mode, difficulty, daily FROM scores ORDER BY score DESC, id DESC"
        ).fetchall()
    return [
        {"score": r[0], "name": r[1], "date": r[2], "mode": r[3], "difficulty": r[4], "daily": r[5]}
        for r in rows
    ]


_COLUMNS = "score, name, played_at, mode, difficulty, daily"


def export_rows() -> list[list]:
    with _connect() as conn:
        return [list(row) for row in conn.execute(f"SELECT {_COLUMNS} FROM scores ORDER BY id")]


def import_rows(rows: list) -> None:
    """Add the rows that aren't here yet (two identical games count as two)."""
    have = collections.Counter(tuple(row) for row in export_rows())
    missing = collections.Counter(tuple(row) for row in rows) - have
    with _connect() as conn:
        conn.executemany(f"INSERT INTO scores ({_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?)", list(missing.elements()))
