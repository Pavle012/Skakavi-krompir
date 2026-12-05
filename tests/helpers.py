"""Shared test helpers."""

import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from game import sim  # noqa: E402


def bot_inputs(cfg: sim.RunConfig, max_points: int = 15, limit: int = 60000) -> tuple[list[int], sim.Run]:
    """A simple deterministic autopilot: returns the jump steps and the finished run."""
    run = sim.Run(cfg, sim.DEFAULT_POWERUP_TYPES)
    jumps: list[int] = []
    while not run.dead and run.steps < limit:
        target = sim.HEIGHT / 2
        for pipe in run.world.pipes:
            if pipe.x + run.scroll + sim.PIPE_W > sim.PLAYER_X - 10:
                target = pipe.gap_center
                break
        jump = run.points < max_points and run.y + sim.SPRITE_H / 2 > target + 15 and run.vy > -2
        if jump:
            jumps.append(run.steps)
        run.step(jump)
    return jumps, run


def temp_data_dir() -> str:
    from shared import dependencies
    path = tempfile.mkdtemp(prefix="skakavi-test-")
    dependencies.set_custom_data_dir(path)
    return path
