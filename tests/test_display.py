import os
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from game import display


class LayoutTests(unittest.TestCase):
    def test_native_size_has_no_bars(self):
        self.assertEqual(display.compute_layout((800, 600)), (1.0, 0, 0, 800, 600))

    def test_any_size_scales_smoothly_not_in_integer_steps(self):
        scale, ox, oy, w, h = display.compute_layout((1500, 1100))
        self.assertAlmostEqual(scale, 1100 / 600)       # height is the limiting side: 1.83x, not 1x or 2x
        self.assertEqual((w, h, oy), (1466, 1100, 0))
        self.assertEqual(ox, (1500 - 1466) // 2)

    def test_letterboxing_is_centred(self):
        scale, ox, oy, w, h = display.compute_layout((1600, 900))
        self.assertEqual((scale, ox, oy, w, h), (1.5, 200, 0, 1200, 900))
        scale, ox, oy, w, h = display.compute_layout((1000, 1000))
        self.assertEqual((ox, oy, w, h), (0, 125, 1000, 750))

    def test_mouse_mapping_round_trips(self):
        for size in ((800, 600), (1600, 900), (1000, 1000), (500, 380), (3840, 2160)):
            layout = display.compute_layout(size)
            scale, ox, oy, _w, _h = layout
            for logical in ((0, 0), (400, 300), (799, 599), (123, 456)):
                window_pos = (ox + logical[0] * scale, oy + logical[1] * scale)
                mapped = display.to_logical(window_pos, layout)
                self.assertLessEqual(abs(mapped[0] - logical[0]), 1)
                self.assertLessEqual(abs(mapped[1] - logical[1]), 1)

    def test_degenerate_window_does_not_crash(self):
        self.assertEqual(display.compute_layout((0, 0))[3:], (1, 1))


if __name__ == "__main__":
    unittest.main()
