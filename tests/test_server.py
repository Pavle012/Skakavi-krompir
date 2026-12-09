import importlib
import os
import sqlite3
import tempfile
import unittest

from game import sim
from tests.helpers import bot_inputs

try:
    from fastapi.testclient import TestClient
except ImportError:  # server extras not installed
    TestClient = None


@unittest.skipIf(TestClient is None, "fastapi/httpx not installed")
class ServerTests(unittest.TestCase):
    def setUp(self):
        self.db = os.path.join(tempfile.mkdtemp(prefix="skakavi-server-"), "test.db")
        os.environ["SKAKAVI_DB"] = self.db
        import server
        self.server = importlib.reload(server)
        for limiter in (self.server.login_limiter, self.server.register_limiter, self.server.submit_limiter,
                        self.server.chat_limiter, self.server.session_limiter):
            limiter.hits.clear()
        self.client_cm = TestClient(self.server.app)
        self.client = self.client_cm.__enter__()

    def tearDown(self):
        self.client_cm.__exit__(None, None, None)

    # --- helpers ---
    def register(self, name, password="secret1"):
        r = self.client.post("/auth/register", json={"username": name, "password": password})
        self.assertEqual(r.status_code, 200, r.text)
        return {"Authorization": f"Bearer {r.json()['token']}"}

    def submission(self, player, seed=4242, difficulty="Normal", mode="Classic", points=8, day=None):
        cfg = sim.RunConfig.standard(seed, difficulty, mode)
        jumps, run = bot_inputs(cfg, max_points=points)
        body = {"player": player, "seed": seed, "config": cfg.to_dict(), "inputs": jumps, "day": day}
        return body, run

    # --- accounts ---
    def test_passwords_are_hashed_and_login_works(self):
        self.register("alice", "hunter22")
        with sqlite3.connect(self.db) as conn:
            stored = conn.execute("SELECT password FROM accounts WHERE username='alice'").fetchone()[0]
        self.assertTrue(stored.startswith("scrypt$"))
        self.assertNotIn("hunter22", stored)
        self.assertEqual(self.client.post("/auth/login", json={"username": "alice", "password": "hunter22"}).status_code, 200)
        self.assertEqual(self.client.post("/auth/login", json={"username": "alice", "password": "nope"}).status_code, 401)
        self.assertEqual(self.client.post("/auth/login", json={"username": "ghost", "password": "x"}).status_code, 404)

    def test_login_does_not_create_accounts_and_register_rejects_duplicates(self):
        self.client.post("/auth/login", json={"username": "squatter", "password": "x"})
        self.assertEqual(self.client.post("/auth/register", json={"username": "squatter", "password": "abcd"}).status_code, 200)
        self.assertEqual(self.client.post("/auth/register", json={"username": "squatter", "password": "abcd"}).status_code, 409)

    def test_plaintext_passwords_are_migrated(self):
        with sqlite3.connect(self.db) as conn:
            conn.execute("INSERT INTO accounts (username, password, created_at) VALUES ('old', 'plain', 1)")
        self.server.init_db()
        self.assertEqual(self.client.post("/auth/login", json={"username": "old", "password": "plain"}).status_code, 200)

    def test_login_is_rate_limited(self):
        self.register("bob", "rightpass")
        codes = [self.client.post("/auth/login", json={"username": "bob", "password": "bad"}).status_code for _ in range(12)]
        self.assertIn(429, codes)

    def test_friend_endpoints_need_a_token(self):
        for path in ("/friends", "/friends/requests", "/chat", "/notifications", "/hosts/friends", "/auth/me"):
            self.assertEqual(self.client.get(path).status_code, 401, path)
        self.assertEqual(self.client.get("/friends", headers={"Authorization": "Bearer forged"}).status_code, 401)

    def test_friends_and_chat_flow_cannot_be_impersonated(self):
        a, b, c = self.register("anna"), self.register("ben"), self.register("cleo")
        self.assertEqual(self.client.post("/friends/request", json={"target": "ben"}, headers=a).status_code, 200)
        self.assertEqual(self.client.post("/chat/send", json={"recipient": "ben", "message": "hi"}, headers=a).status_code, 403)
        self.assertEqual(self.client.post("/friends/accept", json={"requester": "anna"}, headers=c).status_code, 404)
        self.assertEqual(self.client.post("/friends/accept", json={"requester": "anna"}, headers=b).status_code, 200)
        self.assertEqual(self.client.post("/chat/send", json={"recipient": "ben", "message": "hi"}, headers=a).status_code, 200)
        self.assertEqual([m["message"] for m in self.client.get("/chat", headers=b).json()], ["hi"])
        self.assertEqual(self.client.get("/chat", headers=c).json(), [])
        self.assertEqual(self.client.post("/chat/send", json={"recipient": "anna", "message": "x"}, headers=c).status_code, 403)

    # --- verified scores ---
    def test_valid_replay_is_accepted_and_server_score_is_authoritative(self):
        body, run = self.submission("guest1")
        r = self.client.post("/scores/submit", json=body)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["score"], run.points)
        self.assertTrue(r.json()["world_record"])
        board = self.client.get("/leaderboard", params={"mode": "Classic", "difficulty": "Normal"}).json()
        self.assertEqual(board, [{"player": "guest1", "score": run.points}])

    def test_tampered_inputs_change_the_score_instead_of_being_trusted(self):
        body, run = self.submission("cheater", points=10)
        body["inputs"] = body["inputs"][:3]  # fewer jumps -> dies earlier
        r = self.client.post("/scores/submit", json=body)
        self.assertEqual(r.status_code, 200)
        self.assertLess(r.json()["score"], run.points)

    def test_claimed_physics_and_modes_cannot_be_used_to_cheat(self):
        body, run = self.submission("g", points=6)
        honest = self.client.post("/scores/submit", json=body).json()["score"]
        body["config"].update(jump_velocity=30, base_speed=1, speed_increase=0)  # ignored by the server
        self.assertEqual(self.client.post("/scores/submit", json=body).json()["score"], honest)
        body["config"]["game_mode"] = "Zen"  # unknown mode falls back to Classic
        self.assertEqual(self.client.post("/scores/submit", json=body).json()["score"], honest)
        self.assertEqual(self.client.get("/leaderboard", params={"mode": "Zen"}).status_code, 400)

    def test_registered_names_require_their_token(self):
        headers = self.register("realuser")
        body, _ = self.submission("realuser")
        self.assertEqual(self.client.post("/scores/submit", json=body).status_code, 401)
        self.assertEqual(self.client.post("/scores/submit", json=body, headers=headers).status_code, 200)

    def test_leaderboard_is_best_per_player_and_per_category(self):
        for _ in range(2):
            self.client.post("/scores/submit", json=self.submission("p1")[0])
        self.client.post("/scores/submit", json=self.submission("p2", difficulty="Easy", points=3)[0])
        normal = self.client.get("/leaderboard", params={"difficulty": "Normal"}).json()
        self.assertEqual([e["player"] for e in normal], ["p1"])
        easy = self.client.get("/leaderboard", params={"difficulty": "Easy"}).json()
        self.assertEqual([e["player"] for e in easy], ["p2"])
        self.assertEqual(self.client.get("/leaderboard", params={"mode": "Zen"}).status_code, 400)

    def test_daily_challenge_rules(self):
        today = sim.utc_today().isoformat()
        good, _ = self.submission("d1", seed=sim.daily_seed(today), day=today, points=4)
        self.assertEqual(self.client.post("/scores/submit", json=good).status_code, 200)
        wrong_seed, _ = self.submission("d1", seed=1, day=today)
        self.assertEqual(self.client.post("/scores/submit", json=wrong_seed).status_code, 422)
        old = "2020-01-01"
        stale, _ = self.submission("d1", seed=sim.daily_seed(old), day=old)
        self.assertEqual(self.client.post("/scores/submit", json=stale).status_code, 422)
        board = self.client.get("/leaderboard", params={"day": today}).json()
        self.assertEqual([e["player"] for e in board], ["d1"])

    def test_rules_mismatch_is_rejected_loudly_instead_of_scoring_zero(self):
        body, run = self.submission("vplayer", points=6)
        health = self.client.get("/health").json()
        self.assertEqual(health["sim_version"], self.server.SIM_VERSION)
        body["sim_version"] = "deadbeef00"                      # a client with different rules
        r = self.client.post("/scores/submit", json=body)
        self.assertEqual(r.status_code, 409)
        self.assertEqual(r.json()["detail"]["server_version"], self.server.SIM_VERSION)
        self.assertEqual(self.client.get("/leaderboard").json(), [])
        body["sim_version"] = self.server.SIM_VERSION            # matching rules are accepted
        ok = self.client.post("/scores/submit", json=body)
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.json()["score"], run.points)
        self.assertEqual(ok.json()["sim_version"], self.server.SIM_VERSION)
        body.pop("sim_version")                                  # older clients that send none still work
        self.assertEqual(self.client.post("/scores/submit", json=body).status_code, 200)

    def test_legacy_submit_endpoint_is_gone(self):
        self.assertEqual(self.client.post("/submit", json={"player": "x", "score": 999, "secret": "GhrMYxwtogB8"}).status_code, 410)

    def test_database_from_the_previous_version_keeps_working(self):
        """The Pi's existing scores.db (plaintext passwords, no verified columns) must upgrade in place."""
        old = os.path.join(tempfile.mkdtemp(prefix="skakavi-old-"), "old.db")
        with sqlite3.connect(old) as conn:
            conn.executescript("""
                CREATE TABLE scores (id INTEGER PRIMARY KEY AUTOINCREMENT, player TEXT, score INTEGER);
                CREATE TABLE accounts (username TEXT PRIMARY KEY, password TEXT, created_at INTEGER);
                CREATE TABLE friendships (id INTEGER PRIMARY KEY AUTOINCREMENT, user_a TEXT, user_b TEXT,
                    created_at INTEGER, UNIQUE(user_a, user_b));
                CREATE TABLE chat_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, sender TEXT, recipient TEXT,
                    message TEXT, created_at INTEGER);
                INSERT INTO accounts VALUES ('pavle', 'plainpass', 1), ('friend', 'pw2', 2);
                INSERT INTO scores (player, score) VALUES ('pavle', 999);
                INSERT INTO friendships (user_a, user_b, created_at) VALUES ('pavle','friend',3), ('friend','pavle',3);
                INSERT INTO chat_messages (sender, recipient, message, created_at) VALUES ('friend','pavle','hello',4);
            """)
        self.server.DB = old
        self.server.init_db()
        r = self.client.post("/auth/login", json={"username": "pavle", "password": "plainpass"})
        self.assertEqual(r.status_code, 200)
        headers = {"Authorization": f"Bearer {r.json()['token']}"}
        self.assertEqual(self.client.get("/friends", headers=headers).json(), [{"friend": "friend"}])
        self.assertEqual([m["message"] for m in self.client.get("/chat", headers=headers).json()], ["hello"])
        # unverified legacy scores are kept in the file but never shown on the verified boards
        self.assertEqual(self.client.get("/leaderboard").json(), [])
        with sqlite3.connect(old) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0], 1)
            self.assertTrue(conn.execute("SELECT password FROM accounts WHERE username='pavle'").fetchone()[0].startswith("scrypt$"))

    # --- multiplayer ---
    def test_multiplayer_validates_state_and_protects_admin(self):
        r = self.client.post("/multiplayer/sessions", json={"owner": "hosty", "host_name": "h"})
        self.assertEqual(r.status_code, 200)
        sid, key = r.json()["session_id"], r.json()["admin_key"]
        with self.client.websocket_connect(f"/multiplayer/ws/{sid}") as host, \
                self.client.websocket_connect(f"/multiplayer/ws/{sid}") as guest:
            self.assertEqual(host.receive_json()["type"], "welcome")
            self.assertEqual(guest.receive_json()["type"], "welcome")
            host.send_json({"type": "join", "name": "hosty", "admin_key": key})
            guest.send_json({"type": "join", "name": "hosty"})  # same name, no key -> not admin
            session = self.server.multiplayer_sessions[sid]
            import time
            deadline = time.time() + 2
            while time.time() < deadline and sum(1 for p in session.players.values() if p["name"] == "hosty") < 2:
                time.sleep(0.02)
            admins = sorted(p["is_admin"] for p in session.players.values())
            self.assertEqual(admins, [False, True])

            guest.send_json({"type": "update", "x": 100, "y": 200, "rot": 0, "alive": True, "score": 5})
            guest.send_json({"type": "update", "x": 100, "y": 200, "rot": 0, "alive": True, "score": 99999})
            guest.send_json({"type": "update", "x": "boom", "y": 1e12, "rot": 0, "score": 6})
            time.sleep(0.2)
            guest_player = next(p for p in session.players.values() if not p["is_admin"])
            self.assertEqual(guest_player["score"], 5)
            self.assertEqual(guest_player["y"], 200)

        self.assertEqual(self.client.post("/multiplayer/sessions/end", json={"session_id": sid, "admin_key": "wrong"}).status_code, 403)
        self.assertEqual(self.client.post("/multiplayer/sessions/end", json={"session_id": sid, "admin_key": key}).status_code, 200)
        self.assertNotIn(sid, self.server.multiplayer_sessions)


if __name__ == "__main__":
    unittest.main()
