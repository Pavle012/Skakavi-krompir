import os
import tempfile
import unittest

from tools import build_web


class VersionedArchiveTests(unittest.TestCase):
    def setUp(self):
        self.out = tempfile.mkdtemp()
        with open(os.path.join(self.out, "app.apk"), "wb") as fh:
            fh.write(b"game")

    def test_works_with_either_template_and_keeps_the_original(self):
        for line in ('apk = "app.apk"', 'async with platform.fopen("app.apk", "rb") as archive:'):
            page = build_web.versioned_archive(self.out, line)
            name = page.split('"')[1]
            self.assertRegex(name, r"^app-[0-9a-f]{12}\.apk$")
            self.assertTrue(os.path.isfile(os.path.join(self.out, name)))
            self.assertTrue(os.path.isfile(os.path.join(self.out, "app.apk")))

    def test_unknown_template_is_left_working(self):
        self.assertEqual(build_web.versioned_archive(self.out, "<html>"), "<html>")
        self.assertEqual(os.listdir(self.out), ["app.apk"])
