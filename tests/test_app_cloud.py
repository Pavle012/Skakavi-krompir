"""The Android app keeps its data on the phone, and what changed offline reaches the account later."""

import base64
import unittest
from unittest import mock

from game import cloud, records, settings
from shared import dependencies, friends_client, web
from tests.test_cloud import CloudTests


class AppCloudTests(CloudTests):
    def setUp(self):
        super().setUp()
        self.phone: dict[str, str] = {}
        for name, value in (("is_app", lambda: True), ("app_save", self.phone.__setitem__),
                            ("app_load", lambda key: self.phone.get(key, ""))):
            patch = mock.patch.object(web, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def launch(self):
        """Close the app and open it again; the remembered login is still on the phone."""
        self.reset()
        dependencies.set_custom_data_dir(self.device)
        cloud.start()

    def test_guest_scores_survive_a_restart(self):
        self.launch()
        records.add(7, "guest")
        cloud.save_device()
        self.launch()
        self.assertEqual(records.best("Classic", "Normal"), 7)

    def test_offline_changes_are_uploaded_later(self):
        self.launch()
        friends_client.register("tester", "secret123")
        friends_client.save_session("tester")
        settings.set_value("language", "en")
        self.assertTrue(cloud.pull())
        cloud.save_device()

        self.launch()  # offline: nothing is pulled
        friends_client.restore_session("tester")
        settings.load(force=True)
        settings.set_value("language", "sr")
        records.add(9, "tester")
        cloud.save_device()

        self.assertTrue(cloud.pull())  # the connection is back
        self.assertEqual(settings.load()["language"], "sr")
        files = friends_client._request("GET", "/sync")[1]["files"]
        self.assertIn("scores.json", files)
        self.assertIn(b'"sr"', base64.b64decode(files["settings.json"]))


del CloudTests  # its tests already run from test_cloud.py

if __name__ == "__main__":
    unittest.main()
