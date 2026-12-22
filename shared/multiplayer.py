"""Multiplayer client.

Lobbies live on the online service (``server.py``): a host creates a session and
receives an *admin key*; every player connects over a WebSocket.  The server
relays player state (world distance, height, rotation, alive, ready, score) at up to 30 Hz.  Everyone plays the
same seeded world on their own, so a player is drawn at their real distance along it; that way a speed boost makes
somebody pull ahead instead of making them drift out of sync.  Potato skins are tiny PNGs that are sent once, not
in every state update.
"""

import asyncio
import base64
import json
import threading
import time
from typing import Optional

from shared import friends_client, web

if not web.IS_WEB:  # needs raw sockets and ssl
    from shared import wsclient

SEND_INTERVAL = 1 / 30  # state updates are throttled to 30 Hz
OIL_SNAP_PX = 300.0   # a bigger jump in somebody's oil than this is not interpolated
MAX_SKIN_BYTES = 30000  # keep in sync with server.MAX_SKIN_BYTES


def player_state(player: dict) -> str:
    """``"lobby"`` (waiting for a round), ``"ready"``, ``"alive"`` or ``"dead"``."""
    if player.get("ready"):
        return "ready"
    if not player.get("in_round"):
        return "lobby"
    return "alive" if player.get("alive") else "dead"


class SessionHost:
    """Owner side of a lobby: creates the session and ends it again."""

    def __init__(self, admin_name: str):
        self.admin_name = admin_name
        self.session_id: Optional[str] = None
        self.admin_key: Optional[str] = None
        self.running = False

    def start(self, owner: Optional[str] = None, host_name: Optional[str] = None, description: Optional[str] = None,
              public: bool = True) -> bool:
        session = friends_client.create_multiplayer_session(
            owner or self.admin_name, host_name or f"{self.admin_name}'s host",
            description or "Skakavi Krompir host", public=public,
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
    def __init__(self, session_id: str, name: str, admin_key: Optional[str] = None, spectator: bool = False):
        self.session_id = session_id
        self.name = name
        self.admin_key = admin_key
        self.spectator = spectator                 # watch only: not a player, sends nothing (needs server protocol 4)
        self.socket = None
        self.running = False

        self.client_id: Optional[str] = None
        self.current_seed: Optional[int] = None
        self.remote_players: dict[str, dict] = {}
        self.round_id = 0                          # echoed in updates so the server can drop late ones from a past round
        self.server_protocol = 1                   # < 2 = the server doesn't relay distance/skins (needs updating)
        self.self_state: dict = {}
        self.skin_png: Optional[bytes] = None      # our own potato, sent after joining (set before connect())
        self.skins: dict[str, bytes] = {}          # other players' potatoes (PNG bytes), by player id

        # Event flags polled by the main thread
        self.should_start_game = False
        self.mode = "classic"                      # "classic" or "oil", chosen by the host
        self.public = True                         # listed under open lobbies (the host can switch it)
        self.late_join = False                     # we arrived while a round was running (see take_late_join)
        self.join_dist: Optional[float] = None     # Rising Oil: the height to start at when arriving late
        self.round_result: Optional[dict] = None   # Rising Oil: {"winner": id, "match": bool}
        self.attacks: list[str] = []               # sabotage the others sent us
        self.was_kicked = False
        self.connection_error = False
        self.last_error = ""  # human-readable reason of the last connection failure
        self._last_send = 0.0

    def connect(self) -> bool:
        try:
            url = friends_client.multiplayer_websocket_url(self.session_id, spectate=self.spectator)
            self.socket = web.BrowserSocket(url) if web.IS_WEB else wsclient.create_connection(url, timeout=5)
            self.running = True
            if web.IS_WEB:
                self._listener = asyncio.create_task(self.listen_async())
            else:
                threading.Thread(target=self.listen_loop, daemon=True).start()
            if not self.spectator:
                join = {"type": "join", "name": self.name}
                if self.admin_key:
                    join["admin_key"] = self.admin_key
                self.send(join)
                self.send_skin()
            return True
        except Exception as exc:
            print(f"[Client] Connection failed: {exc}")
            self.last_error = str(exc)
            self.connection_error = True
            return False

    async def listen_async(self) -> None:
        """Browser version of :meth:`listen_loop`: check for messages once per frame."""
        while self.running:
            messages, closed = self.socket.poll()
            for data in messages:
                if not self.running:
                    break
                try:
                    self.process_packet(json.loads(data))
                except Exception as exc:
                    print(f"[Client] Bad packet: {exc}")
            if closed and self.running:
                self.connection_error = True
                break
            await asyncio.sleep(1 / 60)
        self.disconnect()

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
            self.round_id = packet.get("round", 0)
            self.server_protocol = packet.get("protocol", 1)
            self.mode = packet.get("mode", "classic")
            if self.spectator and not packet.get("spectator"):
                # an older server would make us a player; leave before anyone notices
                self.last_error = "server too old to spectate"
                self.connection_error = True
                self.disconnect()
                return
            if packet.get("in_progress") and (self.spectator or not self.admin_key):
                self.late_join = True
                self.join_dist = packet.get("join_dist")
                self.should_start_game = True  # straight into the round that is running
        elif p_type == "state_update":
            self.mode = packet.get("mode", self.mode)
            self.public = bool(packet.get("public", self.public))
            active_ids = []
            for p in packet.get("players", []):
                p_id = p["id"]
                active_ids.append(p_id)
                dist = p.get("dist", 0.0)
                info = {"name": p["name"], "alive": p["alive"], "score": p["score"], "ready": p["ready"],
                        "in_round": p.get("in_round", True), "is_admin": p.get("is_admin", False),
                        "wins": p.get("wins", 0)}
                if p_id == self.client_id:
                    self.self_state = {**info, "id": p_id}
                    continue
                surface = p.get("oil")   # None from a server that does not relay it
                rp = self.remote_players.get(p_id)
                if rp is None:
                    self.remote_players[p_id] = {
                        **info, "id": p_id,
                        "target_x": p["x"], "target_y": p["y"], "target_rot": p["rot"], "target_dist": dist,
                        "curr_x": p["x"], "curr_y": p["y"], "curr_rot": p["rot"], "curr_dist": dist,
                        "target_oil": surface, "curr_oil": surface,
                    }
                else:
                    rp.update(info, target_x=p["x"], target_y=p["y"], target_rot=p["rot"], target_dist=dist)
                    if not rp["in_round"]:
                        rp["curr_dist"] = dist
                    old = rp.get("curr_oil")
                    rp["target_oil"] = surface
                    # a new round or a first value: jump there instead of sliding the oil across the screen
                    if surface is None or old is None or not rp["in_round"] or abs(surface - old) > OIL_SNAP_PX:
                        rp["curr_oil"] = surface
            for pid in [pid for pid in self.remote_players if pid not in active_ids]:
                self.remote_players.pop(pid, None)
            for pid in [pid for pid in self.skins if pid not in active_ids]:
                self.skins.pop(pid, None)
        elif p_type == "skin":
            try:
                raw = base64.b64decode(packet.get("data", ""), validate=True)
            except ValueError:
                return
            if packet.get("id") and 0 < len(raw) <= MAX_SKIN_BYTES:
                self.skins[packet["id"]] = raw
        elif p_type == "start_game":
            self.current_seed = packet["seed"]
            self.round_id = packet.get("round", self.round_id)
            self.mode = packet.get("mode", "classic")
            self.round_result = None
            self.should_start_game = True
        elif p_type == "round_over":
            self.round_result = {"winner": packet.get("winner"), "match": bool(packet.get("match"))}
        elif p_type == "sabotage":
            if packet.get("kind") in ("grease", "ink", "surge"):
                self.attacks.append(packet["kind"])
        elif p_type == "kicked":
            self.was_kicked = True
            self.disconnect()

    def update_interpolation(self, lerp_factor: float = 0.3) -> None:
        for p in list(self.remote_players.values()):
            p["curr_x"] += (p["target_x"] - p["curr_x"]) * lerp_factor
            p["curr_y"] += (p["target_y"] - p["curr_y"]) * lerp_factor
            p["curr_rot"] += (p["target_rot"] - p["curr_rot"]) * lerp_factor
            p["curr_dist"] += (p["target_dist"] - p["curr_dist"]) * lerp_factor
            if p.get("curr_oil") is not None and p.get("target_oil") is not None:
                p["curr_oil"] += (p["target_oil"] - p["curr_oil"]) * lerp_factor

    @property
    def is_admin(self) -> bool:
        return bool(self.admin_key)

    def take_late_join(self) -> tuple[bool, Optional[float]]:
        """``(arrived mid-round, Rising Oil start height)``, reported once: the next call says no."""
        late, height = self.late_join, self.join_dist
        self.late_join, self.join_dist = False, None
        return late, height

    def roster(self) -> list[dict]:
        """Everyone in the lobby (yourself first) as rows with a ``state`` of lobby/alive/dead/ready."""
        rows = []
        if self.client_id and not self.spectator:
            me = {"alive": True, "ready": False, "in_round": False, "score": 0, "is_admin": self.is_admin}
            me.update(self.self_state)
            rows.append({**me, "id": self.client_id, "name": self.name, "is_you": True})
        for rp in list(self.remote_players.values()):
            rows.append({**rp, "is_you": False})
        for row in rows:
            row["state"] = player_state(row)
        return rows

    def send_update(self, x, y, rot, alive, score, dist=None, force: bool = False,
                    oil: Optional[float] = None) -> None:
        if self.spectator:
            return
        now = time.monotonic()
        if not force and now - self._last_send < SEND_INTERVAL:
            return
        self._last_send = now
        packet = {"type": "update", "x": round(x, 1), "y": round(y, 1), "rot": round(rot, 1),
                  "alive": alive, "score": score, "round": self.round_id}
        if dist is not None:
            packet["dist"] = round(dist, 1)
        if oil is not None:
            packet["oil"] = round(oil, 1)
        self.send(packet)

    def send_skin(self) -> None:
        if not self.spectator and self.skin_png and len(self.skin_png) <= MAX_SKIN_BYTES:
            self.send({"type": "skin", "data": base64.b64encode(self.skin_png).decode("ascii")})

    def send_ready(self, ready_state: bool) -> None:
        if self.spectator:
            return
        self.send({"type": "ready", "ready": ready_state})

    def admin_public(self, public: bool) -> None:
        self.send({"type": "admin_public", "public": bool(public)})

    def admin_mode(self, mode: str) -> None:
        self.send({"type": "admin_mode", "mode": mode})

    def send_sabotage(self, kind: str) -> None:
        self.send({"type": "sabotage", "kind": kind})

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
