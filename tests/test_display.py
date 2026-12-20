import os
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from game import display, settings


class PlanTests(unittest.TestCase):
    def plan(self, window, setting):
        return display.compute_plan(window, setting)

    def test_scale_one_is_pixel_for_pixel_like_before_v3(self):
        p = self.plan((800, 600), 1.0)
        self.assertEqual((p.canvas_w, p.canvas_h, p.scale, p.ox, p.oy), (800, 600, 1.0, 0, 0))

    def test_bigger_window_shows_more_instead_of_stretching(self):
        p = self.plan((1280, 720), 1.0)
        self.assertEqual((p.canvas_w, p.canvas_h, p.scale), (1280, 720, 1.0))

    def test_scale_two_makes_everything_twice_as_big(self):
        p = self.plan((1600, 1200), 2.0)
        self.assertEqual((p.canvas_w, p.canvas_h, p.scale), (800, 600, 2.0))
        p = self.plan((1920, 1080), 1.5)
        self.assertEqual((p.canvas_w, p.canvas_h, p.scale), (1280, 720, 1.5))

    def test_half_step_scales_exist(self):
        self.assertEqual(settings.SCALE_CHOICES, (0.0, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0))

    def test_scale_never_makes_the_canvas_smaller_than_800x600(self):
        p = self.plan((1280, 720), 2.0)  # 2x would leave 640x360: use the largest scale that still fits
        self.assertGreaterEqual(p.canvas_w, 800)
        self.assertGreaterEqual(p.canvas_h, 600)
        self.assertAlmostEqual(p.scale, 1.2)
        p = self.plan((400, 300), 1.0)
        self.assertEqual((p.canvas_w, p.canvas_h, p.scale), (800, 600, 0.5))

    def test_wide_windows_use_the_whole_window_no_black_bars(self):
        p = self.plan((2560, 1003), 1.0)  # the ultra-wide window from a real bug report
        self.assertEqual((p.canvas_w, p.canvas_h, p.scale, p.ox, p.oy), (2560, 1003, 1.0, 0, 0))

    def test_only_absurd_windows_get_bars(self):
        p = self.plan((5000, 3000), 1.0)
        self.assertEqual((p.canvas_w, p.canvas_h), display.MAX_CANVAS)
        self.assertGreater(p.ox, 0)

    def test_fit_mode_keeps_the_old_stretch_behaviour(self):
        p = self.plan((1600, 900), 0.0)
        self.assertEqual((p.canvas_w, p.canvas_h, p.scale, p.ox, p.oy), (800, 600, 1.5, 200, 0))

    def test_canvas_never_exceeds_the_window(self):
        for window in ((801, 601), (1366, 768), (1920, 1080), (2560, 1440), (1000, 1000), (3440, 1440)):
            for setting in settings.SCALE_CHOICES:
                p = self.plan(window, setting)
                self.assertLessEqual(p.out_w, window[0])
                self.assertLessEqual(p.out_h, window[1])
                self.assertGreaterEqual(p.ox, 0)
                self.assertGreaterEqual(p.oy, 0)

    def test_mouse_mapping_round_trips(self):
        for window in ((800, 600), (1280, 720), (1600, 900), (3840, 2160)):
            for setting in settings.SCALE_CHOICES:
                p = self.plan(window, setting)
                for logical in ((0, 0), (400, 300), (799, 599), (123, 456)):
                    pos = (p.ox + logical[0] * p.scale, p.oy + logical[1] * p.scale)
                    mapped = display.to_canvas(pos, p)
                    self.assertLessEqual(abs(mapped[0] - logical[0]), 1)
                    self.assertLessEqual(abs(mapped[1] - logical[1]), 1)

    def test_playfield_is_centred_vertically(self):
        self.assertEqual(display.field_offset(600), 0)
        self.assertEqual(display.field_offset(720), 60)
        self.assertEqual(display.field_offset(1200), 300)

    def test_degenerate_window_does_not_crash(self):
        self.assertEqual(self.plan((0, 0), 1.0).canvas_w, 800)


class RuntimeTests(unittest.TestCase):
    """Drives the real window code on SDL's dummy driver."""

    def setUp(self):
        import pygame
        pygame.init()
        self.pygame = pygame
        display.init(scale=1.0)

    def test_resizing_the_window_reallocates_the_canvas_without_stretching(self):
        before = display.version()
        self.pygame.display.set_mode((1280, 720), self.pygame.RESIZABLE)
        display.present()
        self.assertEqual(display.canvas().get_size(), (1280, 720))
        self.assertGreater(display.version(), before)
        self.assertEqual(display.field_offset(display.canvas().get_height()), 60)  # playfield centred in 720px

    def test_changing_the_scale_resizes_the_window_and_keeps_native_pixels(self):
        display.set_scale(2.0)
        self.assertEqual(self.pygame.display.get_surface().get_size(), (1600, 1200))
        self.assertEqual(display.canvas().get_size(), (800, 600))
        display.set_scale(1.5)
        self.assertEqual(self.pygame.display.get_surface().get_size(), (1200, 900))
        display.set_scale(1.0)
        self.assertEqual(self.pygame.display.get_surface().get_size(), (800, 600))

    def test_frame_phase_timing_is_collected_while_the_fps_counter_shows(self):
        display.show_fps = True
        for d in (display._wait, display._work, display._flip):
            d.clear()
        display._mark_events = display._mark_present_end = 0.0
        try:
            for _ in range(4):
                display.events()
                display.canvas().fill((0, 0, 0))
                display.present()
            self.assertGreaterEqual(len(display._work), 3)
            self.assertGreaterEqual(len(display._flip), 3)
            self.assertGreaterEqual(len(display._wait), 2)
            self.assertIn("work", display._phase_text())
        finally:
            display.show_fps = False
            for d in (display._wait, display._work, display._flip):
                d.clear()
            display._mark_events = display._mark_present_end = 0.0
            display._times.clear()
            display._fps_label = None

    def test_no_timing_is_collected_while_the_fps_counter_is_off(self):
        for d in (display._wait, display._work, display._flip):
            d.clear()
        display.events()
        display.present()
        self.assertEqual((len(display._wait), len(display._work), len(display._flip)), (0, 0, 0))

    def test_fullscreen_round_trip_restores_the_window(self):
        display.set_scale(1.5)
        display.set_fullscreen(True)
        self.assertTrue(display.is_fullscreen())
        display.set_fullscreen(False)
        self.assertEqual(self.pygame.display.get_surface().get_size(), (1200, 900))

    def test_fps_counter_shows_even_when_the_canvas_is_cleared_every_frame(self):
        """Regression (#28): the counter used to be drawn on the canvas after it was copied to the window."""
        display.show_fps = True
        display._times.clear()
        display._fps_label = None
        try:
            for _ in range(3):
                display.canvas().fill((0, 0, 0))  # gameplay and most menus redraw everything each frame
                display.present()
            window = self.pygame.display.get_surface()
            h = window.get_height()
            corner = [window.get_at((x, y))[:3] for x in range(6, 30) for y in range(h - 24, h - 6)]
            self.assertTrue(any(c != (0, 0, 0) for c in corner))
        finally:
            display.show_fps = False
            display._times.clear()
            display._fps_label = None


if __name__ == "__main__":
    unittest.main()
