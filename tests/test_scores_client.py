import os
import unittest
from unittest import mock

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
os.environ.setdefault("SDL_AUDIODRIVER", "dummy")

from game import scores, sim
from shared import friends_client


def submit(status, data):
    with mock.patch.object(friends_client, "_request", return_value=(status, data)) as req:
        result = scores.submit_run("p", sim.RunConfig.standard(1), [1, 2], None)
    return result, req


class SubmitResultTests(unittest.TestCase):
    def test_payload_carries_the_rules_fingerprint(self):
        _result, req = submit(200, {"score": 3})
        payload = req.call_args.args[2]
        self.assertEqual(payload["sim_version"], sim.sim_version(None))
        self.assertEqual(payload["inputs"], [1, 2])

    def test_success_passes_the_servers_answer_through(self):
        result, _ = submit(200, {"score": 5, "rank": 2})
        self.assertEqual(result, {"score": 5, "rank": 2})

    def test_every_failure_becomes_an_error_code_never_silence(self):
        self.assertEqual(submit(0, None)[0], {"error": "offline"})
        self.assertEqual(submit(401, {"detail": "x"})[0]["error"], "auth")
        self.assertEqual(submit(429, {"detail": "x"})[0]["error"], "rate")
        self.assertEqual(submit(422, {"detail": "Run did not end"})[0]["error"], "rejected")
        version = submit(409, {"detail": {"error": "version_mismatch", "server_version": "aaa", "client_version": "bbb"}})[0]
        self.assertEqual((version["error"], version["server_version"], version["client_version"]), ("version", "aaa", "bbb"))

    def test_server_version_lookup(self):
        with mock.patch.object(friends_client, "_request", return_value=(200, {"status": "ok", "sim_version": "abc"})):
            self.assertEqual(scores.server_sim_version(), "abc")
        with mock.patch.object(friends_client, "_request", return_value=(200, {"status": "ok"})):
            self.assertIsNone(scores.server_sim_version())  # an older server reports none
        with mock.patch.object(friends_client, "_request", return_value=(0, None)):
            self.assertIsNone(scores.server_sim_version())


if __name__ == "__main__":
    unittest.main()
