import importlib
import os
import socket
import tempfile
import threading
import time
import unittest

from shared import friends_client, multiplayer, wsclient

try:
    import uvicorn
except ImportError:  # server extras not installed
    uvicorn = None


class FrameTests(unittest.TestCase):
    def test_accept_key_matches_the_rfc_example(self):
        self.assertEqual(wsclient.accept_key("dGhlIHNhbXBsZSBub25jZQ=="), "s3pPLMBiTxaQ9kYGzzhZRbK+xOo=")

    def test_client_frames_are_masked_and_round_trip(self):
        for size in (0, 5, 125, 126, 1000, 70000):  # all three length encodings
            payload = bytes(range(256)) * (size // 256 + 1)
            payload = payload[:size]
            frame = wsclient.encode_frame(wsclient.OP_TEXT, payload, mask=True)
            self.assertTrue(frame[1] & 0x80, "client frames must be masked")
            a, b = socket.socketpair()
            try:
                a.sendall(frame)
                reader = wsclient.WebSocket(b)
                fin, opcode, decoded = reader._read_frame()
            finally:
                a.close()
                b.close()
            self.assertEqual((fin, opcode, decoded), (True, wsclient.OP_TEXT, payload))

    def test_rfc_unmasked_server_text_frame(self):
        a, b = socket.socketpair()
        try:
            a.sendall(bytes([0x81, 0x05]) + b"Hello")
            self.assertEqual(wsclient.WebSocket(b).recv(), "Hello")
        finally:
            a.close()
            b.close()

    def test_ping_is_answered_and_close_ends_recv(self):
        a, b = socket.socketpair()
        try:
            ws = wsclient.WebSocket(b)
            a.sendall(wsclient.encode_frame(wsclient.OP_PING, b"hi", mask=False))
            a.sendall(wsclient.encode_frame(wsclient.OP_TEXT, b"after", mask=False))
            self.assertEqual(ws.recv(), "after")
            reply = wsclient.WebSocket(a)._read_frame()          # the pong the client sent back
            self.assertEqual((reply[1], reply[2]), (wsclient.OP_PONG, b"hi"))
            a.sendall(wsclient.encode_frame(wsclient.OP_CLOSE, b"\x03\xe8", mask=False))
            self.assertIsNone(ws.recv())
            self.assertFalse(ws.connected)
        finally:
            a.close()
            b.close()

    def test_fragmented_message_is_reassembled(self):
        a, b = socket.socketpair()
        try:
            a.sendall(wsclient.encode_frame(wsclient.OP_TEXT, b"Hel", mask=False, fin=False))
            a.sendall(wsclient.encode_frame(wsclient.OP_CONT, b"lo", mask=False))
            self.assertEqual(wsclient.WebSocket(b).recv(), "Hello")
        finally:
            a.close()
            b.close()

    def test_bad_urls_and_unreachable_hosts_raise_a_clear_error(self):
        with self.assertRaises(wsclient.WebSocketError):
            wsclient.create_connection("http://example.com/")
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()  # nothing listens here any more
        with self.assertRaises(wsclient.WebSocketError):
            wsclient.create_connection(f"ws://127.0.0.1:{port}/x", timeout=1)

    def test_no_third_party_websocket_package_is_needed(self):
        import sys
        self.assertNotIn("websocket", sys.modules.get("shared.multiplayer").__dict__)


@unittest.skipIf(uvicorn is None, "uvicorn not installed")
class LiveServerTests(unittest.TestCase):
    """The real client against the real server over a TCP socket."""

    def setUp(self):
        os.environ["SKAKAVI_DB"] = os.path.join(tempfile.mkdtemp(prefix="skakavi-ws-"), "ws.db")
        import server
        self.server_module = importlib.reload(server)
        probe = socket.socket()
        probe.bind(("127.0.0.1", 0))
        self.port = probe.getsockname()[1]
        probe.close()
        self.uv = uvicorn.Server(uvicorn.Config(self.server_module.app, host="127.0.0.1", port=self.port, log_level="error"))
        self.thread = threading.Thread(target=self.uv.run, daemon=True)
        self.thread.start()
        deadline = time.time() + 10
        while not self.uv.started and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(self.uv.started, "test server did not start")
        self.old_url = friends_client.DIRECTORY_URL
        friends_client.DIRECTORY_URL = f"http://127.0.0.1:{self.port}"

    def tearDown(self):
        friends_client.DIRECTORY_URL = self.old_url
        self.uv.should_exit = True
        self.thread.join(timeout=10)

    def wait_for(self, condition, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            if condition():
                return True
            time.sleep(0.03)
        return False

    def test_lobby_round_trip_over_real_sockets(self):
        session = friends_client.create_multiplayer_session("Hosty", "Hosty's host")
        host = multiplayer.GameClient(session["session_id"], "Hosty", session["admin_key"])
        guest = multiplayer.GameClient(session["session_id"], "Joiner")
        self.assertTrue(host.connect(), host.last_error)
        self.assertTrue(guest.connect(), guest.last_error)
        try:
            self.assertTrue(self.wait_for(lambda: host.client_id and guest.client_id))
            guest.send_update(100, 250, 5, True, 3, force=True)
            self.assertTrue(self.wait_for(lambda: any(p["score"] == 3 for p in host.remote_players.values())))
            guest.admin_start()  # not the admin: ignored
            time.sleep(0.3)
            self.assertFalse(host.should_start_game)
            host.admin_start()
            self.assertTrue(self.wait_for(lambda: host.should_start_game and guest.should_start_game))
            self.assertEqual(host.current_seed, guest.current_seed)
        finally:
            host.disconnect()
            guest.disconnect()

    def test_connecting_to_a_missing_lobby_reports_why(self):
        client = multiplayer.GameClient("no-such-lobby", "X")
        self.assertFalse(client.connect())
        self.assertTrue(client.last_error)
        self.assertTrue(client.connection_error)


if __name__ == "__main__":
    unittest.main()
