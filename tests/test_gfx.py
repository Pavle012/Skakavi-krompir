"""Sharp (full-resolution) rendering: a canvas of real pixels that game code still addresses in logical units."""

import os
import unittest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

import pygame

from game import display, fonts, gfx, render, sim


class HiSurfaceTests(unittest.TestCase):
    def setUp(self):
        pygame.init()
        pygame.display.set_mode((100, 100))
        gfx.set_scale(2.0)

    def tearDown(self):
        gfx.set_scale(1.0)

    def test_size_is_logical_but_pixels_are_physical(self):
        s = gfx.Hi((40, 30), pygame.SRCALPHA)
        self.assertEqual(s.get_size(), (40, 30))
        self.assertEqual((s.get_width(), s.get_height()), (40, 30))
        self.assertEqual(s.physical_size(), (80, 60))
        self.assertEqual(s.get_rect(center=(10, 10)).center, (10, 10))

    def test_fill_and_draw_use_logical_units(self):
        s = gfx.Hi((20, 20))
        s.fill((0, 0, 0))
        gfx.rect(s, (255, 0, 0), (2, 2, 4, 4))
        self.assertEqual(tuple(s.get_at((4, 4)))[:3], (255, 0, 0))    # physical 4..11 is red
        self.assertEqual(tuple(s.get_at((11, 11)))[:3], (255, 0, 0))
        self.assertEqual(tuple(s.get_at((12, 12)))[:3], (0, 0, 0))
        self.assertEqual(tuple(s.get_at((3, 3)))[:3], (0, 0, 0))
        s.fill((0, 0, 255), pygame.Rect(10, 10, 2, 2))
        self.assertEqual(tuple(s.get_at((20, 20)))[:3], (0, 0, 255))
        self.assertEqual(tuple(s.get_at((24, 24)))[:3], (0, 0, 0))

    def test_neighbouring_rects_leave_no_gap(self):
        gfx.set_scale(1.5)
        s = gfx.Hi((20, 10))
        s.fill((0, 0, 0))
        for x in range(0, 20, 3):
            gfx.rect(s, (255, 255, 255), (x, 0, 3, 10))
        for px in range(30):
            self.assertEqual(tuple(s.get_at((px, 5)))[:3], (255, 255, 255), px)

    def test_blitting_a_hi_onto_a_hi_is_a_plain_copy(self):
        src = gfx.Hi((10, 10))
        src.fill((9, 99, 199))
        dst = gfx.Hi((30, 30))
        dst.fill((0, 0, 0))
        dst.blit(src, (5, 5))
        self.assertEqual(tuple(dst.get_at((10, 10)))[:3], (9, 99, 199))
        self.assertEqual(tuple(dst.get_at((29, 29)))[:3], (9, 99, 199))
        self.assertEqual(tuple(dst.get_at((30, 30)))[:3], (0, 0, 0))

    def test_an_ordinary_surface_is_enlarged_when_blitted(self):
        plain = pygame.Surface((10, 10))
        plain.fill((200, 100, 50))
        dst = gfx.Hi((30, 30))
        dst.fill((0, 0, 0))
        dst.blit(plain, (5, 5))
        self.assertEqual(tuple(dst.get_at((10, 10)))[:3], (200, 100, 50))
        self.assertEqual(tuple(dst.get_at((29, 29)))[:3], (200, 100, 50))
        self.assertEqual(tuple(dst.get_at((31, 31)))[:3], (0, 0, 0))

    def test_blit_area_is_logical_too(self):
        src = gfx.Hi((20, 20))
        src.fill((0, 0, 0))
        src.fill((255, 255, 255), pygame.Rect(10, 0, 10, 20))
        dst = gfx.Hi((20, 20))
        dst.fill((9, 9, 9))
        dst.blit(src, (0, 0), pygame.Rect(10, 0, 10, 20))
        self.assertEqual(tuple(dst.get_at((1, 1)))[:3], (255, 255, 255))
        self.assertEqual(tuple(dst.get_at((21, 1)))[:3], (9, 9, 9))

    def test_a_clip_rect_is_logical(self):
        s = gfx.Hi((20, 20))
        s.fill((0, 0, 0))
        s.set_clip(pygame.Rect(0, 0, 5, 5))
        s.fill((255, 255, 255))
        s.set_clip(None)
        self.assertEqual(tuple(s.get_at((9, 9)))[:3], (255, 255, 255))
        self.assertEqual(tuple(s.get_at((10, 10)))[:3], (0, 0, 0))
        self.assertEqual(s.get_clip().size, (20, 20))

    def test_copy_keeps_the_scale(self):
        s = gfx.Hi((10, 12))
        c = s.copy()
        self.assertIsInstance(c, gfx.Hi)
        self.assertEqual((c.get_size(), c.scale), ((10, 12), 2.0))

    def test_a_surface_from_another_scale_is_resized_not_misdrawn(self):
        old = gfx.Hi((10, 10))
        old.fill((255, 0, 0))
        gfx.set_scale(3.0)
        dst = gfx.Hi((30, 30))
        dst.fill((0, 0, 0))
        dst.blit(old, (0, 0))
        self.assertEqual(tuple(dst.get_at((29, 29)))[:3], (255, 0, 0))
        self.assertEqual(tuple(dst.get_at((31, 31)))[:3], (0, 0, 0))

    def test_transforms_keep_the_logical_size(self):
        s = gfx.Hi((10, 20))
        big = gfx.smoothscale(s, (30, 40))
        self.assertEqual((big.get_size(), big.physical_size()), ((30, 40), (60, 80)))
        self.assertIsInstance(gfx.rotate(s, 90), gfx.Hi)
        self.assertEqual(gfx.rotate(s, 90).get_size(), (20, 10))

    def test_plain_surfaces_are_untouched_by_the_wrappers(self):
        plain = pygame.Surface((10, 10))
        plain.fill((0, 0, 0))
        gfx.rect(plain, (255, 255, 255), (2, 2, 2, 2))
        gfx.circle(plain, (255, 255, 255), (7, 7), 1)
        self.assertEqual(tuple(plain.get_at((2, 2)))[:3], (255, 255, 255))
        self.assertEqual(tuple(plain.get_at((4, 4)))[:3], (0, 0, 0))
        self.assertEqual(tuple(plain.get_at((7, 7)))[:3], (255, 255, 255))

    def test_scale_one_gives_plain_surfaces(self):
        gfx.set_scale(1.0)
        self.assertFalse(gfx.active())
        self.assertNotIsInstance(gfx.surface((5, 5)), gfx.Hi)

    def test_caches_are_dropped_when_the_scale_changes(self):
        cache = gfx.scaled_cache({"x": 1})
        gfx.set_scale(2.5)
        self.assertEqual(cache, {})


class SharpFontTests(unittest.TestCase):
    def setUp(self):
        pygame.init()
        pygame.display.set_mode((100, 100))
        fonts.clear()

    def tearDown(self):
        gfx.set_scale(1.0)
        fonts.clear()

    def test_text_is_rendered_at_the_real_size_but_measures_the_same(self):
        flat = fonts.font(30).render("Skakavi", True, (255, 255, 255))
        gfx.set_scale(2.0)
        sharp = fonts.font(30).render("Skakavi", True, (255, 255, 255))
        self.assertIsInstance(sharp, gfx.Hi)
        self.assertAlmostEqual(sharp.get_width(), flat.get_width(), delta=3)
        self.assertAlmostEqual(sharp.get_height(), flat.get_height(), delta=3)
        self.assertGreater(sharp.physical_size()[0], flat.get_width() * 1.8)

    def test_the_font_follows_the_scale(self):
        gfx.set_scale(2.0)
        a = fonts.font(20)
        gfx.set_scale(3.0)
        b = fonts.font(20)
        self.assertIsNot(a, b)
        self.assertEqual(b.scale, 3.0)
        gfx.set_scale(1.0)
        self.assertIsInstance(fonts.font(20), pygame.font.Font)


class SpriteTests(unittest.TestCase):
    def setUp(self):
        pygame.init()
        pygame.display.set_mode((100, 100))

    def tearDown(self):
        gfx.set_scale(1.0)

    def test_sprites_come_from_the_full_size_picture_at_the_real_size(self):
        full = pygame.Surface((400, 300), pygame.SRCALPHA)
        full.fill((255, 200, 0, 255))
        small = pygame.transform.smoothscale(full, (sim.SPRITE_W, sim.SPRITE_H))
        cache = render.SpriteCache(small, source=full)
        self.assertNotIsInstance(cache.get(0), gfx.Hi)
        gfx.set_scale(2.0)
        img = cache.get(0)
        self.assertIsInstance(img, gfx.Hi)
        self.assertEqual(img.get_size(), (sim.SPRITE_W, sim.SPRITE_H))
        self.assertEqual(img.physical_size(), (sim.SPRITE_W * 2, sim.SPRITE_H * 2))
        gfx.set_scale(1.0)
        self.assertNotIsInstance(cache.get(0), gfx.Hi)


class SharpCanvasTests(unittest.TestCase):
    def setUp(self):
        pygame.init()
        display.init(scale=1.0)

    def tearDown(self):
        display.set_scale(1.0)

    def test_a_scaled_canvas_holds_the_windows_real_pixels(self):
        display.set_scale(2.0)
        cv = display.canvas()
        self.assertIsInstance(cv, gfx.Hi)
        self.assertEqual(cv.get_size(), (800, 600))
        self.assertEqual(cv.physical_size(), (1600, 1200))
        self.assertEqual(pygame.display.get_surface().get_size(), (1600, 1200))

    def test_present_copies_the_pixels_without_resampling(self):
        display.set_scale(2.0)
        cv = display.canvas()
        cv.fill((0, 0, 0))
        gfx.rect(cv, (255, 255, 255), (10, 10, 1, 1))  # one logical pixel = a 2x2 block of real pixels
        display.present()
        window = pygame.display.get_surface()
        self.assertEqual(tuple(window.get_at((20, 20)))[:3], (255, 255, 255))
        self.assertEqual(tuple(window.get_at((21, 21)))[:3], (255, 255, 255))
        self.assertEqual(tuple(window.get_at((22, 22)))[:3], (0, 0, 0))
        self.assertEqual(tuple(window.get_at((19, 19)))[:3], (0, 0, 0))

    def test_scale_one_keeps_a_plain_canvas(self):
        self.assertNotIsInstance(display.canvas(), gfx.Hi)
        display.set_scale(1.5)
        self.assertIsInstance(display.canvas(), gfx.Hi)
        display.set_scale(1.0)
        self.assertNotIsInstance(display.canvas(), gfx.Hi)
        self.assertFalse(gfx.active())

    def test_the_fit_setting_is_sharp_too(self):
        display.set_scale(0.0)
        pygame.display.set_mode((1000, 750), pygame.RESIZABLE)
        display.present()
        cv = display.canvas()
        self.assertIsInstance(cv, gfx.Hi)
        self.assertEqual(cv.get_size(), (800, 600))
        self.assertEqual(cv.physical_size(), (1000, 750))

    def test_a_whole_frame_looks_the_same_as_at_scale_one(self):
        """Draw the same frame at 1x and at 2x: shrunk back, the 2x frame must match the 1x one."""
        from game import fx, pygame_ui

        def frame():
            cv = display.canvas()
            cv.fill((40, 60, 90))
            fx.draw_wave_title(cv, "Skakavi", (400, 100), 54, t=0.0)
            pygame_ui.draw_button(cv, pygame.Rect(300, 300, 200, 50), "Play", (60, 140, 220), (90, 170, 250), 0.0, 24)
            gfx.circle(cv, (255, 200, 0), (150, 450), 40)
            gfx.line(cv, (255, 255, 255), (10, 580), (700, 560), 3)
            display.present()
            return pygame.display.get_surface().copy()

        flat = frame()
        display.set_scale(2.0)
        sharp = pygame.transform.smoothscale(frame(), (800, 600))
        total = 0
        for x in range(0, 800, 4):
            for y in range(0, 600, 4):
                a, b = flat.get_at((x, y)), sharp.get_at((x, y))
                total += abs(a.r - b.r) + abs(a.g - b.g) + abs(a.b - b.b)
        self.assertLess(total / (200 * 150 * 3), 4.0)


class SourceRuleTests(unittest.TestCase):
    def test_game_code_draws_through_gfx(self):
        """``pygame.draw`` straight onto the canvas would be drawn at the wrong size when sharp rendering is on."""
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "game")
        offenders = []
        for name in sorted(os.listdir(root)):
            if name.endswith(".py") and name != "gfx.py":
                with open(os.path.join(root, name), encoding="utf-8") as fh:
                    if "pygame.draw." in fh.read():
                        offenders.append(name)
        self.assertEqual(offenders, [], "use game.gfx (rect, circle, line, ...) instead of pygame.draw")


class WebSizeTests(unittest.TestCase):
    def test_the_browser_window_is_drawn_in_its_real_pixels(self):
        self.assertEqual(display.web_pixel_size((1366, 768), 1.0), (1366, 768))
        self.assertEqual(display.web_pixel_size((800, 360), 2.0), (1600, 720))

    def test_huge_windows_are_capped_so_weak_computers_keep_up(self):
        w, h = display.web_pixel_size((3840, 2160), 1.0)
        self.assertLessEqual(w * h, display.WEB_MAX_PIXELS + 2000)
        self.assertAlmostEqual(w / h, 3840 / 2160, places=2)

    def test_the_sharp_web_canvas_keeps_the_logical_layout_of_the_stretched_one(self):
        # 1920x1080: the same ~1067x600 logical canvas as before, now at 1.8 real pixels per logical one
        p = display.compute_plan((1920, 1080), display.WEB_SHARP_SETTING)
        self.assertEqual((p.canvas_w, p.canvas_h), (1066, 600))
        self.assertAlmostEqual(p.scale, 1.8)
        self.assertEqual((p.out_w, p.out_h), (1919, 1080))
        # a phone held upright keeps the 800-wide, taller canvas
        p = display.compute_plan((1080, 2400), display.WEB_SHARP_SETTING)
        self.assertEqual(p.canvas_w, 800)
        self.assertGreater(p.canvas_h, 1700)


if __name__ == "__main__":
    unittest.main()
