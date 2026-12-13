"""The cheap blending helpers must look like the full-screen blits they replace, and /release must cache."""

import os
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame
from fastapi.testclient import TestClient

import server
from game import fx
from shared import web


class BlendingTests(unittest.TestCase):
    def test_wash_matches_a_translucent_sheet(self):
        a, b = pygame.Surface((8, 8), depth=32), pygame.Surface((8, 8), depth=32)
        sheet = pygame.Surface((8, 8), pygame.SRCALPHA)
        for base, color, alpha in (((200, 100, 30), (90, 130, 255), 34), ((10, 250, 90), (255, 255, 255), 200)):
            a.fill(base)
            b.fill(base)
            sheet.fill((*color, alpha))
            a.blit(sheet, (0, 0))
            fx.wash(b, color, alpha)
            for x, y in zip(a.get_at((3, 3))[:3], b.get_at((3, 3))[:3]):
                self.assertLessEqual(abs(x - y), 3)

    def test_overlapping_areas_are_merged(self):
        merged = fx._merge([pygame.Rect(0, 0, 10, 10), pygame.Rect(30, 0, 10, 10), pygame.Rect(5, 0, 30, 5)])
        self.assertEqual(merged, [pygame.Rect(0, 0, 40, 10)])


class BrowserScriptTests(unittest.TestCase):
    def test_injected_script_is_ascii(self):
        """Pygbag's eval garbles other characters; write them as \\uXXXX."""
        self.assertTrue(web._JS.isascii())


class ReleaseTests(unittest.TestCase):
    def test_release_is_fetched_once(self):
        data = {"tag": "v1", "assets": []}
        with mock.patch.object(server, "fetch_release", return_value=data) as fetch, \
                mock.patch.dict(server._release_cache, {"at": 0.0, "data": None}):
            client = TestClient(server.app)
            self.assertEqual(client.get("/release").json(), data)
            self.assertEqual(client.get("/release").json(), data)
        self.assertEqual(fetch.call_count, 1)


if __name__ == "__main__":
    unittest.main()
