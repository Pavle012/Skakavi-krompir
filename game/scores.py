"""Local score list and the public (server-verified) leaderboard."""

from typing import Optional

from game import pygame_ui, records, sim
from game.i18n import t
from shared import friends_client


# ---------------------------------------------------------------------------
# Online API
# ---------------------------------------------------------------------------
def category_label(mode: str, difficulty: str, day: Optional[str]) -> str:
    if day:
        return t("scores.daily_label", day=day)
    return f"{t('mode.' + mode)} · {t('difficulty.' + difficulty)}"


def submit_run(player: str, cfg: sim.RunConfig, inputs: list[int], day: Optional[str] = None,
               powerup_types: Optional[list] = None) -> dict:
    """Send a run to the server, which re-simulates it to verify the score.

    Always returns a dict: the server's answer (``score``, ``rank``, ...) or ``{"error": code, ...}`` where
    code is ``offline``, ``version``, ``auth``, ``rate`` or ``rejected`` - callers must show it, never swallow it.
    """
    payload = {"player": player, "seed": cfg.seed, "config": cfg.to_dict(), "inputs": inputs, "day": day,
               "sim_version": sim.sim_version(powerup_types)}
    return _submit_result(*friends_client._request("POST", "/scores/submit", payload))


async def submit_run_web(player: str, cfg: sim.RunConfig, inputs: list[int], day: Optional[str] = None,
                         powerup_types: Optional[list] = None) -> dict:
    """:func:`submit_run` for the browser, without freezing the death animation."""
    payload = {"player": player, "seed": cfg.seed, "config": cfg.to_dict(), "inputs": inputs, "day": day,
               "sim_version": sim.sim_version(powerup_types)}
    return _submit_result(*await friends_client.request_async("POST", "/scores/submit", payload))


def _submit_result(status: int, data) -> dict:
    if status == 200 and isinstance(data, dict):
        return data
    detail = data.get("detail") if isinstance(data, dict) else None
    print(f"[Scores] submission failed (status {status}): {detail}")
    if status == 0:
        return {"error": "offline"}
    if status == 409 and isinstance(detail, dict):
        print(f"[Scores] game version {detail.get('client_version')} vs server {detail.get('server_version')}: "
              "update the game or the server so both run the same code")
        return {"error": "version", **{k: v for k, v in detail.items() if k != "error"}}
    return {"error": {401: "auth", 429: "rate"}.get(status, "rejected"), "detail": str(detail)}


def server_sim_version() -> Optional[str]:
    """The rules fingerprint the server is running (``None`` if unreachable or too old to report one)."""
    status, data = friends_client._request("GET", "/health")
    if status == 200 and isinstance(data, dict):
        return data.get("sim_version")
    return None


def get_leaderboard(mode: str, difficulty: str, day: Optional[str] = None, limit: int = 15) -> Optional[list]:
    params = {"mode": mode, "difficulty": difficulty, "limit": limit}
    if day:
        params["day"] = day
    status, data = friends_client._request("GET", "/leaderboard", params=params)
    return data if status == 200 and isinstance(data, list) else None


def get_world_record(mode: str, difficulty: str, day: Optional[str] = None) -> Optional[int]:
    """Top score of a category, or ``None`` when offline / empty."""
    board = get_leaderboard(mode, difficulty, day, limit=1)
    if board:
        return int(board[0]["score"])
    return None


# ---------------------------------------------------------------------------
# UI
# ---------------------------------------------------------------------------
async def start() -> None:
    """Local scores overlay."""
    entries = records.all_scores()
    rows = [
        (str(e["score"]), e["name"], f"{t('mode.' + e['mode'])} · {t('difficulty.' + e['difficulty'])}"
         + (" ★" if e["daily"] else ""), e["date"])
        for e in entries
    ]
    columns = [(t("scores.col_score"), 0.16), (t("scores.col_name"), 0.26),
               (t("scores.col_category"), 0.30), (t("scores.col_date"), 0.28)]

    if entries:
        top = entries[0]
        extra = [t("scores.top", score=top["score"], name=top["name"], date=top["date"])]
    else:
        extra = [t("scores.none"), t("scores.none_hint")]

    result = await pygame_ui.draw_scrollable_list(
        title=t("scores.local_title"), rows=rows, columns=columns, extra_info=extra,
        footer_buttons=[{"label": t("scores.public"), "value": "public", "color": (52, 100, 180), "hover": (40, 80, 150)}],
    )
    if result == ("footer", "public"):
        await start_public()


async def start_public(mode: str = "Classic", difficulty: str = "Normal", day: Optional[str] = None) -> None:
    """Public leaderboard overlay with a button to cycle through the categories."""
    categories = [(m, d, None) for m in sim.GAME_MODES for d in sim.DIFFICULTIES]
    categories.append((mode, difficulty, sim.utc_today().isoformat()))
    current = (mode, difficulty, day)
    if current not in categories:
        categories.insert(0, current)
    index = categories.index(current)

    while True:
        mode, difficulty, day = categories[index]
        board = get_leaderboard(mode, difficulty, day)
        if board:
            rows = [(f"#{i + 1}", str(e["score"]), e["player"]) for i, e in enumerate(board)]
            extra = [category_label(mode, difficulty, day)]
        else:
            rows = []
            extra = [category_label(mode, difficulty, day),
                     t("scores.fetch_failed") if board is None else t("scores.empty")]
        result = await pygame_ui.draw_scrollable_list(
            title=t("scores.public_title"), rows=rows,
            columns=[(t("scores.col_rank"), 0.18), (t("scores.col_score"), 0.27), (t("scores.col_player"), 0.55)],
            extra_info=extra,
            footer_buttons=[{"label": t("scores.next_category"), "value": "next",
                             "color": (52, 100, 180), "hover": (40, 80, 150)}],
        )
        if result == ("footer", "next"):
            index = (index + 1) % len(categories)
            continue
        return
