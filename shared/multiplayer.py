"""Multiplayer client.

Lobbies live on the online service (``server.py``): a host creates a session and
receives an *admin key*; every player connects over a WebSocket.  The server
relays player state (position, rotation, alive, score) at up to 30 Hz.
"""

import json
import threading
import time
from typing import Optional

from shared import friends_client, wsclient

SEND_INTERVAL = 1 / 30  # state updates are throttled to 30 Hz


class SessionHost:
    """Owner side of a lobby: creates the session and ends it again."""

    def __init__(self, admin_name: str):
        self.admin_name = admin_name
        self.session_id: Optional[str] = None
        self.admin_key: Optional[str] = None
        self.running = False

    def start(self, owner: Optional[str] = None, host_name: Optional[str] = None, description: Optional[str] = None) -> bool:
        session = friends_client.create_multiplayer_session(
            owner or self.admin_name, host_name or f"{self.admin_name}'s host",
            description or "Skakavi Krompir host",
        )
        if not session:
            print("[Host] Failed to create multiplayer session")
            return False
        self.session_id = session["session_id"]
        self.admin_key = session.get("admin_key")
        self.running = True
        return True

    def stop(self) -> None:
        if self.session_id and self.admin_key:
            friends_client.end_multiplayer_session(self.session_id, self.admin_key)
        self.running = False
        self.session_id = None


class GameClient:
    def __init__(self, session_id: str, name: str, admin_key: Optional[str] = None):
        self.session_id = session_id
        self.name = name
        self.admin_key = admin_key
        self.socket = None
        self.running = False

        self.client_id: Optional[str] = None
        self.current_seed: Optional[int] = None
        self.remote_players: dict[str, dict] = {}

        # Event flags polled by the main thread
        self.should_start_game = False
        self.was_kicked = False
        self.connection_error = False
        self.last_error = ""  # human-readable reason of the last connection failure
        self._last_send = 0.0

    def connect(self) -> bool:
        try:
            self.socket = wsclient.create_connection(friends_client.multiplayer_websocket_url(self.session_id), timeout=5)
            self.running = True
            threading.Thread(target=self.listen_loop, daemon=True).start()
            join = {"type": "join", "name": self.name}
            if self.admin_key:
                join["admin_key"] = self.admin_key
            self.send(join)
            return True
        except Exception as exc:
            print(f"[Client] Connection failed: {exc}")
            self.last_error = str(exc)
            self.connection_error = True
            return False

    def listen_loop(self) -> None:
        while self.running:
            try:
                data = self.socket.recv()
                if not data:
                    break
                self.process_packet(json.loads(data))
            except Exception as exc:
                if self.running:
                    print(f"[Client] Listen error: {exc}")
                    self.connection_error = True
                break
        self.disconnect()

    def process_packet(self, packet: dict) -> None:
        p_type = packet.get("type")
        if p_type == "welcome":
            self.client_id = packet["id"]
            self.current_seed = packet["seed"]
        elif p_type == "state_update":
            active_ids = []
            for p in packet.get("players", []):
                p_id = p["id"]
                active_ids.append(p_id)
                if p_id == self.client_id:
                    continue
                rp = self.remote_players.get(p_id)
                if rp is None:
                    self.remote_players[p_id] = {
                        "name": p["name"], "alive": p["alive"], "score": p["score"], "ready": p["ready"],
                        "target_x": p["x"], "target_y": p["y"], "target_rot": p["rot"],
                        "curr_x": p["x"], "curr_y": p["y"], "curr_rot": p["rot"],
                    }
                else:
                    rp.update(name=p["name"], alive=p["alive"], score=p["score"], ready=p["ready"],
                              target_x=p["x"], target_y=p["y"], target_rot=p["rot"])
            for pid in [pid for pid in self.remote_players if pid not in active_ids]:
                del self.remote_players[pid]
        elif p_type == "start_game":
            self.current_seed = packet["seed"]
            self.should_start_game = True
        elif p_type == "kicked":
            self.was_kicked = True
            self.disconnect()

    def update_interpolation(self, lerp_factor: float = 0.3) -> None:
        for p in self.remote_players.values():
            p["curr_x"] += (p["target_x"] - p["curr_x"]) * lerp_factor
            p["curr_y"] += (p["target_y"] - p["curr_y"]) * lerp_factor
            p["curr_rot"] += (p["target_rot"] - p["curr_rot"]) * lerp_factor

    def send_update(self, x, y, rot, alive, score, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_send < SEND_INTERVAL:
            return
        self._last_send = now
        self.send({"type": "update", "x": round(x, 1), "y": round(y, 1), "rot": round(rot, 1),
                   "alive": alive, "score": score})

    def send_ready(self, ready_state: bool) -> None:
        self.send({"type": "ready", "ready": ready_state})

    def admin_start(self) -> None:
        self.send({"type": "admin_start"})

    def admin_kick(self, target_id: str) -> None:
        self.send({"type": "admin_kick", "target_id": target_id})

    def send(self, data: dict) -> None:
        if not self.running or not self.socket:
            return
        try:
            self.socket.send(json.dumps(data))
        except Exception:
            self.connection_error = True
            self.disconnect()

    def disconnect(self) -> None:
        self.running = False
        try:
            self.socket.close()
        except Exception:
            pass
