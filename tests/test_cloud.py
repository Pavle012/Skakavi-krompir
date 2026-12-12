"""Cloud save end to end: the real client code against the real server app."""

import base64
import json
import os
import tempfile
import unittest
from unittest import mock

from fastapi.testclient import TestClient

import server
from game import cloud, records, settings
from shared import dependencies, friends_client
from tests.helpers import temp_data_dir


class CloudTests(unittest.TestCase):
    def setUp(self):
        temp_data_dir()
        self.device = dependencies.get_user_data_dir()
        database = mock.patch.object(server, "DB", os.path.join(tempfile.mkdtemp(), "s.db"))
        database.start()
        self.addCleanup(database.stop)
        server.init_db()
        server.register_limiter.hits.clear()
        self.client = TestClient(server.app)

        def request(method, path, payload=None, params=None):
            headers = {"Authorization": f"Bearer {friends_client._token}"} if friends_client._token else {}
            r = self.client.request(method, path, json=payload, params=params, headers=headers)
            return r.status_code, r.json()

        patch = mock.patch.object(friends_client, "_request", request)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.reset)

    def reset(self):
        friends_client.clear_session()
        cloud._user = None
        settings._cache = None
        dependencies.set_device_dir(None)
        dependencies.set_custom_data_dir(None)

    def new_run(self, register=False):
        """Restart the game on this device and sign in."""
        self.reset()
        dependencies.set_custom_data_dir(self.device)
        cloud.start()
        action = friends_client.register if register else friends_client.login
        self.assertEqual(action("ana", "secret"), friends_client.AUTH_OK)
        self.assertTrue(cloud.pull())

    def test_data_follows_the_account_and_stays_off_the_device(self):
        self.new_run(register=True)
        records.add(7, "ana")
        settings.set_value("language", "sr")
        cloud.push(wait=True)
        self.assertNotIn("scores.db", os.listdir(self.device))
        self.new_run()
        self.assertEqual(records.best("Classic", "Normal"), 7)
        self.assertEqual(settings.get("language"), "sr")

    def test_old_local_scores_are_imported_once(self):
        records.add(12, "ana")
        self.new_run(register=True)
        self.new_run()
        self.assertEqual([r["score"] for r in records.all_scores()], [12])

    def test_two_devices_are_merged(self):
        self.new_run(register=True)
        for score in (3, 9):
            row = [score, "ana", "2026-01-01 10:00", "Classic", "Normal", None]
            encoded = base64.b64encode(json.dumps([row]).encode()).decode()
            self.assertTrue(friends_client._ok("PUT", "/sync", {"files": {"scores.json": encoded}}))
        self.new_run()
        self.assertEqual(sorted(r["score"] for r in records.all_scores()), [3, 9])

    def test_bad_paths_are_ignored_and_guests_refused(self):
        self.new_run(register=True)
        friends_client._ok("PUT", "/sync", {"files": {"../evil": "aGk=", "replays/../../x.json": "aGk="}})
        self.assertNotIn("../evil", friends_client._request("GET", "/sync")[1]["files"])
        friends_client.clear_session()
        self.assertEqual(friends_client._request("GET", "/sync")[0], 401)


class WebSiteTests(unittest.TestCase):
    def test_web_files_are_never_cached_blindly(self):
        folder = tempfile.mkdtemp()
        with open(os.path.join(folder, "index.html"), "w", encoding="utf-8") as fh:
            fh.write("hi")
        with mock.patch.object(server, "WEB_DIR", folder):
            client = TestClient(server.web_site())
            self.assertEqual(client.get("/").headers["cache-control"], "no-cache")


if __name__ == "__main__":
    unittest.main()
