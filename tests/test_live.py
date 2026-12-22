"""Watching solo games: what a watcher re-simulates has to be exactly what the player played."""

import importlib
import json
import os
import tempfile
import unittest

from game import oil, sim
from shared import live
from tests.helpers import temp_data_dir


class Pipe:
    """A publisher's link straight into the server's LiveRun, and from there to a viewer."""

    closed = False

    def __init__(self, run=None):
        self.run, self.out = run, []

    def send(self, message):
        if self.run is not None and "type" in message:
            self.run.handle(json.loads(json.dumps(message)))

    def poll(self):
        out, self.out = self.out, []
        return out


class LiveTests(unittest.TestCase):
    def setUp(self):
        temp_data_dir()
        os.environ["SKAKAVI_DB"] = os.path.join(tempfile.mkdtemp(prefix="skakavi-live-"), "test.db")
        try:
            import server
        except ImportError:
            self.skipTest("server extras not installed")
        self.server = importlib.reload(server)
        self.run_ = self.server.LiveRun()
        self.pub = live.Publisher("token", Pipe(self.run_), clock=lambda: 0.0)

    def watch(self):
        link = Pipe()
        viewer = live.Viewer("p", "token", link)
        link.out = self.run_.snapshot()
        viewer.poll()
        return viewer

    def test_a_classic_run_is_reproduced(self):
        cfg = sim.RunConfig.standard(42)
        self.pub.start({"mode": "classic", "seed": cfg.seed, "config": cfg.to_dict()})
        played = sim.Run(cfg)
        while not played.dead:
            jump = played.y > 320 and played.vy > 0
            self.pub.step(played.steps, jump)
            played.step(jump)
            if played.steps % 7 == 0:
                self.pub.flush(force=True)
        self.pub.end()
        viewer = self.watch()
        seen = sim.Run(sim.RunConfig.from_dict(viewer.run["config"], viewer.run["seed"]))
        while seen.steps < viewer.steps and not seen.dead:
            seen.step(seen.steps in viewer.jumps)
        self.assertTrue(viewer.ended)
        self.assertEqual((seen.steps, seen.y, seen.scroll, seen.points),
                         (played.steps, played.y, played.scroll, played.points))

    def test_a_rising_oil_climb_is_reproduced(self):
        self.pub.start({"mode": "oil", "seed": 7})
        played = oil.Climb(7)
        while not played.dead:
            move, jump = (1, -1, 0)[played.steps // 40 % 3], played.steps % 33 == 0
            self.pub.step(played.steps, jump, move)
            played.step(move, jump)
        self.pub.end()
        viewer = self.watch()
        seen, move = oil.Climb(viewer.run["seed"]), 0
        while seen.steps < viewer.steps and not seen.dead:
            move = viewer.move_at(seen.steps, move)
            seen.step(move, seen.steps in viewer.jumps)
        self.assertEqual((seen.steps, seen.x, seen.y, seen.oil), (played.steps, played.x, played.y, played.oil))

    def test_nonsense_is_ignored(self):
        self.run_.handle({"type": "ticks", "steps": 5, "jumps": [], "moves": []})   # before any run
        self.run_.handle({"type": "start", "run": {"mode": "oil", "seed": 1}})
        for bad in ({"steps": "9"}, {"steps": 10**9}, {"jumps": [99]}, {"moves": [[1, 5]]}):
            self.run_.handle({"type": "ticks", "steps": 5, "jumps": [], "moves": [], **bad})
        self.assertEqual(self.run_.steps, 0)

    def test_pacing_follows_real_time_and_catches_up(self):
        pacer = live.Pacer()
        self.assertEqual(pacer.take(0, 30, 0.05), 3)
        self.assertEqual(pacer.take(0, 600, 0.05), 570)
        self.assertEqual(pacer.take(600, 600, 0.05), 0)


if __name__ == "__main__":
    unittest.main()
