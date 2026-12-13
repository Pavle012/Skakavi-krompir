import io
import os
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame

from game import mpview


class SkinTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pygame.init()
        pygame.display.set_mode((1, 1))
        cls.potato = pygame.Surface((20, 20), pygame.SRCALPHA)
        cls.potato.fill((200, 150, 50, 255))

    def test_web_skin_round_trip_never_uses_in_memory_files(self):
        """The browser's pygame raises RuntimeError on file objects: only real paths may be used."""
        real_load, real_save = pygame.image.load, pygame.image.save

        def load(source, *args):
            self.assertNotIsInstance(source, io.IOBase)
            return real_load(source, *args)

        def save(surface, target, *args):
            self.assertNotIsInstance(target, io.IOBase)
            return real_save(surface, target, *args)

        with mock.patch.object(mpview.web, "IS_WEB", True), \
                mock.patch.object(pygame.image, "load", load), mock.patch.object(pygame.image, "save", save):
            raw = mpview.encode_skin(self.potato)
            self.assertIsNotNone(raw)
            self.assertEqual(mpview.decode_skin(raw).get_at((5, 5)), (200, 150, 50, 255))

    def test_unloadable_skin_falls_back_to_the_default(self):
        default = object()
        skins = mpview.RemoteSkins(default)
        with mock.patch.object(mpview, "decode_skin", side_effect=RuntimeError("can't access resource on platform")):
            self.assertIs(skins.sprites("p1", b"png"), default)


if __name__ == "__main__":
    unittest.main()
