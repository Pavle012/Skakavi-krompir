"""Browser touch input: in lists a drag scrolls, a tap still clicks."""

import unittest

import pygame

from game import display


def mouse(kind, x, y):
    return pygame.event.Event(kind, pos=(x, y), button=1, rel=(0, 0))


class TouchScrollTests(unittest.TestCase):
    def test_tap_is_delivered_on_release(self):
        self.assertEqual(display._touch_scroll([mouse(pygame.MOUSEBUTTONDOWN, 10, 10)]), [])
        out = display._touch_scroll([mouse(pygame.MOUSEBUTTONUP, 11, 11)])
        self.assertEqual([e.type for e in out], [pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP])

    def test_drag_scrolls_and_never_clicks(self):
        out = display._touch_scroll([
            mouse(pygame.MOUSEBUTTONDOWN, 10, 300), mouse(pygame.MOUSEMOTION, 10, 260),
            mouse(pygame.MOUSEMOTION, 10, 172), mouse(pygame.MOUSEBUTTONUP, 10, 172)])
        self.assertEqual([e.type for e in out], [pygame.MOUSEWHEEL])
        self.assertEqual(out[0].y, -1.0)


if __name__ == "__main__":
    unittest.main()
