"""The loading screen runs a blocking call without freezing, passes results and errors through."""

import asyncio
import os
import time
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from game import display, fonts, loading, settings
from tests.helpers import temp_data_dir


class LoadingTests(unittest.TestCase):
    def setUp(self):
        temp_data_dir()
        settings._cache = None
        pygame.init()
        fonts.clear()
        display.init(scale=1.0)

    def test_returns_result_of_a_quick_call(self):
        self.assertEqual(asyncio.run(loading.run(lambda a, b: a + b, 2, 3)), 5)

    def test_slow_call_draws_the_screen_and_returns(self):
        frames = []
        original = loading.draw
        loading.draw = lambda *a: (frames.append(a), original(*a))[1]
        self.addCleanup(setattr, loading, "draw", original)

        def slow():
            time.sleep(0.6)
            return "done"

        self.assertEqual(asyncio.run(loading.run(slow, message="Wait")), "done")
        self.assertTrue(frames, "a call slower than SHOW_AFTER must show the loading screen")

    def test_quick_call_shows_nothing(self):
        frames = []
        original = loading.draw
        loading.draw = lambda *a: frames.append(a)
        self.addCleanup(setattr, loading, "draw", original)
        asyncio.run(loading.run(lambda: None))
        self.assertEqual(frames, [])

    def test_message_can_be_a_function_that_changes_while_waiting(self):
        shown = []
        original = loading.draw
        loading.draw = lambda backdrop, text, elapsed: shown.append(text)
        self.addCleanup(setattr, loading, "draw", original)
        counter = iter(range(1000))

        def slow():
            time.sleep(0.6)

        asyncio.run(loading.run(slow, message=lambda: f"step {next(counter)}"))
        self.assertGreater(len(set(shown)), 1, "the text is re-read every frame")
        self.assertTrue(all(text.startswith("step ") for text in shown))

    def test_errors_are_raised_in_the_caller(self):
        def boom():
            raise ValueError("nope")

        with self.assertRaises(ValueError):
            asyncio.run(loading.run(boom))


if __name__ == "__main__":
    unittest.main()
