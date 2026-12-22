"""Skakavi Krompir online service: accounts, friends, chat, lobbies and verified scores.

Run from the repository root (it imports ``game.sim`` to re-simulate replays)::

    uvicorn server:app --host 0.0.0.0 --port 8000

Environment: ``SKAKAVI_DB`` (SQLite path, default ``scores.db``).
"""

import asyncio
import base64
import binascii
import collections
import contextlib
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import socket
import sqlite3
import struct
import threading
import time
import urllib.request
import uuid
from collections import defaultdict, deque
from datetime import date
from typing import Any, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from game import oil, sim

DB = os.environ.get("SKAKAVI_DB", "scores.db")
ROOT = os.path.dirname(os.path.abspath(__file__))
POWERUP_TYPES = sim.load_powerup_types(os.path.join(ROOT, "assets"))
SIM_VERSION = sim.sim_version(POWERUP_TYPES)

SESSION_TTL = 60 * 24 * 3600
MAX_NAME_LEN = 24
MAX_SESSIONS = 50
MAX_PLAYERS_PER_SESSION = 16
MAX_SPECTATORS = 8
LATE_JOIN_SCORE_SLACK = 3  # metres: a Rising Oil latecomer starts a little under the average (see join_dist)
SESSION_IDLE_SECONDS = 300
MAX_SKIN_BYTES = 30000   # a potato skin is a tiny PNG (the client sends it at sprite size)
MAX_SKIN_DIM = 256
MP_PROTOCOL = 4  # 4: open lobbies, spectators, late joins; 3: Rising Oil; 2: world distance + skins + round counter (shown in /health and the welcome packet)
MAX_TEXT = 1024    # biggest websocket message, except for a skin
MAX_SKIN_TEXT = MAX_SKIN_BYTES * 4 // 3 + 200
MAX_WORLD_DIST = 5_000_000  # px a run can travel (30 min at the top speed is ~3M)
SCRYPT_PARAMS = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------
class RateLimiter:
    """Sliding-window limiter: at most ``limit`` hits per ``window`` seconds per key."""

    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self.hits: dict[str, deque] = defaultdict(deque)
        self.lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        with self.lock:
            q = self.hits[key]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                return False
            q.append(now)
            if not q:
                self.hits.pop(key, None)
            return True


login_limiter = RateLimiter(10, 300)
register_limiter = RateLimiter(5, 3600)
submit_limiter = RateLimiter(30, 60)
chat_limiter = RateLimiter(30, 60)
session_limiter = RateLimiter(10, 300)
sync_limiter = RateLimiter(120, 60)
lobby_list_limiter = RateLimiter(60, 60)
WEB_URL = os.environ.get("SKAKAVI_WEB_URL", "").strip().rstrip("/")  # where the browser version is public
verify_slots = threading.BoundedSemaphore(2)


def client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return forwarded or (request.client.host if request.client else "unknown")


def clean_name(raw: str) -> str:
    """Validate a player name (1-24 printable characters)."""
    name = raw.strip()
    if not name or len(name) > MAX_NAME_LEN or not name.isprintable():
        raise HTTPException(status_code=400, detail="Invalid name")
    return name


def now() -> int:
    return int(time.time())


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
@contextlib.contextmanager
def db():
    conn = sqlite3.connect(DB, timeout=10)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **SCRYPT_PARAMS)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), **SCRYPT_PARAMS)
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def init_db() -> None:
    with db() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("""CREATE TABLE IF NOT EXISTS scores (
            id INTEGER PRIMARY KEY AUTOINCREMENT, player TEXT, score INTEGER)""")
        existing = {row[1] for row in conn.execute("PRAGMA table_info(scores)")}
        for column, ddl in (
            ("mode", "TEXT DEFAULT 'Classic'"), ("difficulty", "TEXT DEFAULT 'Normal'"), ("day", "TEXT"),
            ("verified", "INTEGER DEFAULT 0"), ("steps", "INTEGER"), ("created_at", "INTEGER"),
        ):
            if column not in existing:
                conn.execute(f"ALTER TABLE scores ADD COLUMN {column} {ddl}")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_scores_board ON scores (verified, mode, difficulty, day)")
        conn.execute("""CREATE TABLE IF NOT EXISTS accounts (
            username TEXT PRIMARY KEY, password TEXT, created_at INTEGER)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY, username TEXT, created_at INTEGER, expires_at INTEGER)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS friend_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT, requester TEXT, target TEXT, message TEXT,
            status TEXT, created_at INTEGER, UNIQUE(requester, target))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS friendships (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_a TEXT, user_b TEXT, created_at INTEGER,
            UNIQUE(user_a, user_b))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS hosts (
            id INTEGER PRIMARY KEY AUTOINCREMENT, owner TEXT UNIQUE, host_name TEXT, external_ip TEXT,
            port INTEGER, description TEXT, updated_at INTEGER, session_id TEXT)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS chat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT, sender TEXT, recipient TEXT, message TEXT, created_at INTEGER)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT, username TEXT, kind TEXT, payload TEXT,
            created_at INTEGER, read_at INTEGER, UNIQUE(username, kind, payload))""")
        # Hash any plaintext passwords left over from older versions.
        for username, stored in conn.execute("SELECT username, password FROM accounts").fetchall():
            if not str(stored).startswith("scrypt$"):
                conn.execute("UPDATE accounts SET password = ? WHERE username = ?",
                             (hash_password(str(stored)), username))
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now(),))
        conn.execute("""CREATE TABLE IF NOT EXISTS game_invites (
            id INTEGER PRIMARY KEY AUTOINCREMENT, sender TEXT, target TEXT, session_id TEXT,
            status TEXT, created_at INTEGER, UNIQUE(sender, target))""")
        conn.execute("""CREATE TABLE IF NOT EXISTS user_files (
            username TEXT, path TEXT, data BLOB, updated INTEGER, PRIMARY KEY (username, path))""")


# ---------------------------------------------------------------------------
# The browser version of the game, on its own port
# ---------------------------------------------------------------------------
WEB_PORT = int(os.environ.get("SKAKAVI_WEB_PORT", "28437"))  # 0 turns it off
WEB_DIR = os.environ.get("SKAKAVI_WEB_DIR", os.path.join(ROOT, "build", "web", "app", "build", "web"))


def web_site():
    """The built web files, plus the whole API on the same origin (so no CORS, and lobbies are shared)."""
    from fastapi.staticfiles import StaticFiles

    files = StaticFiles(directory=WEB_DIR, html=True)

    async def site(scope, receive, send):
        path = scope.get("path", "")
        if (scope["type"] == "http" and scope["method"] in ("GET", "HEAD")
                and (path == "/" or os.path.isfile(os.path.join(WEB_DIR, os.path.basename(path))))):
            async def send_fresh(message):
                if message["type"] == "http.response.start":  # always revalidate; proxies must not keep it
                    message["headers"] = [*message.get("headers", []), (b"cache-control", b"no-cache")]
                await send(message)

            await files(scope, receive, send_fresh)
        else:
            await app(scope, receive, send)

    return site


def start_web_server():
    """Serve :func:`web_site` on ``WEB_PORT`` inside the running event loop; ``None`` if not built."""
    if not WEB_PORT or not os.path.isfile(os.path.join(WEB_DIR, "index.html")):
        return None
    import uvicorn

    class SecondServer(uvicorn.Server):
        def capture_signals(self):  # the main server handles Ctrl+C / systemd stop
            return contextlib.nullcontext()

    sock = socket.socket()
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("0.0.0.0", WEB_PORT))
    except OSError as exc:
        sock.close()
        print(f"[web] port {WEB_PORT} is unavailable: {exc}")
        return None
    server = SecondServer(uvicorn.Config(web_site(), lifespan="off"))
    print(f"[web] game served on port {WEB_PORT}", flush=True)
    return server, asyncio.create_task(server.serve(sockets=[sock]))


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    web_server = start_web_server()
    yield
    if web_server:
        web_server[0].should_exit = True
        await web_server[1]
    for session in list(multiplayer_sessions.values()):
        session.running = False


app = FastAPI(title="Skakavi Krompir service", lifespan=lifespan)
# The Android app ships the game inside itself, so its requests come from this made-up origin.
APP_ORIGIN = "https://appassets.androidplatform.net"
app.add_middleware(CORSMiddleware, allow_origins=[APP_ORIGIN], allow_methods=["GET", "POST", "PUT", "DELETE", "PATCH"],
                   allow_headers=["Authorization", "Content-Type", "ngrok-skip-browser-warning"])


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------
def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(username: str) -> str:
    token = secrets.token_urlsafe(32)
    with db() as conn:
        conn.execute("INSERT INTO sessions (token_hash, username, created_at, expires_at) VALUES (?, ?, ?, ?)",
                     (_token_hash(token), username, now(), now() + SESSION_TTL))
    return token


def user_from_header(authorization: Optional[str]) -> Optional[str]:
    if not authorization or not authorization.lower().startswith("bearer "):
        return None
    token = authorization[7:].strip()
    with db() as conn:
        row = conn.execute("SELECT username FROM sessions WHERE token_hash = ? AND expires_at > ?",
                           (_token_hash(token), now())).fetchone()
    return row[0] if row else None


def optional_user(authorization: Optional[str] = Header(default=None)) -> Optional[str]:
    return user_from_header(authorization)


def current_user(authorization: Optional[str] = Header(default=None)) -> str:
    user = user_from_header(authorization)
    if not user:
        raise HTTPException(status_code=401, detail="Sign in required")
    return user


class AuthRequest(BaseModel):
    username: str = Field(max_length=64)
    password: str = Field(max_length=128)


# Who is online: signed-in players that polled /lobby/state within PRESENCE_TTL seconds (in memory only).
PRESENCE_TTL = 20
INVITE_TTL = 600
presence: dict[str, float] = {}
user_skins: dict[str, tuple[str, str]] = {}  # online player -> (short hash, base64 PNG) of their potato
live_runs: dict[str, "LiveRun"] = {}  # username -> the solo game they are streaming


def online_users() -> list[str]:
    cutoff = time.time() - PRESENCE_TTL
    for name in [n for n, seen in presence.items() if seen < cutoff]:
        presence.pop(name, None)
        if name not in live_runs:
            user_skins.pop(name, None)
    return sorted(set(presence) | set(live_runs), key=str.lower)   # whoever is playing is online too


def _notify_friends_online(username: str) -> None:
    for friend in friends_of(username):
        add_notification(friend, "friend_online", f"{username} is online")


@app.post("/auth/register")
def auth_register(auth: AuthRequest, request: Request):
    if not register_limiter.allow(client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many sign-ups")
    username = clean_name(auth.username)
    if len(auth.password) < 4:
        raise HTTPException(status_code=400, detail="Password too short")
    with db() as conn:
        if conn.execute("SELECT 1 FROM accounts WHERE username = ?", (username,)).fetchone():
            raise HTTPException(status_code=409, detail="Name already taken")
        conn.execute("INSERT INTO accounts (username, password, created_at) VALUES (?, ?, ?)",
                     (username, hash_password(auth.password), now()))
    return {"status": "created", "username": username, "token": issue_token(username)}


@app.post("/auth/login")
def auth_login(auth: AuthRequest, request: Request):
    username = auth.username.strip()
    if not username or not auth.password:
        raise HTTPException(status_code=400, detail="Username and password required")
    if not (login_limiter.allow(f"ip:{client_ip(request)}") and login_limiter.allow(f"user:{username}")):
        raise HTTPException(status_code=429, detail="Too many attempts, try later")
    with db() as conn:
        row = conn.execute("SELECT password FROM accounts WHERE username = ?", (username,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="No such account")
    if not verify_password(auth.password, row[0]):
        raise HTTPException(status_code=401, detail="Invalid password")
    _notify_friends_online(username)
    return {"status": "login", "username": username, "token": issue_token(username)}


@app.get("/auth/me")
def auth_me(user: str = Depends(current_user)):
    return {"username": user}


@app.post("/auth/logout")
def auth_logout(authorization: Optional[str] = Header(default=None)):
    gone = user_from_header(authorization)
    if gone:
        presence.pop(gone, None)
        user_skins.pop(gone, None)
    if authorization and authorization.lower().startswith("bearer "):
        with db() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(authorization[7:].strip()),))
    return {"status": "ok"}


def account_exists(username: str) -> bool:
    with db() as conn:
        return conn.execute("SELECT 1 FROM accounts WHERE username = ?", (username,)).fetchone() is not None


# ---------------------------------------------------------------------------
# Cloud save (the player's own files; see game/cloud.py)
# ---------------------------------------------------------------------------
SYNC_PATHS = re.compile(
    r"(settings|achievements|stats|scores)\.json|potato\.png|font\.ttf"
    r"|replays/[A-Za-z0-9_\-]{1,80}\.json|sounds/(jump|death|score|powerup|music)\.(wav|mp3|ogg)")
SYNC_MAX_FILE = 8_000_000
SYNC_MAX_TOTAL = 40_000_000  # per account
SYNC_MAX_FILES = 1000


def merge_file(path: str, old: bytes, new: bytes) -> bytes:
    """Scores, stats and achievements only ever grow, so two devices are combined instead of overwritten."""
    try:
        a, b = json.loads(old), json.loads(new)
        if path == "scores.json":
            have = collections.Counter(tuple(row) for row in a)
            have |= collections.Counter(tuple(row) for row in b)
            return json.dumps([list(row) for row in have.elements()]).encode()
        if path == "stats.json":
            return json.dumps({k: max(a.get(k, 0), b.get(k, 0)) for k in {*a, *b}}).encode()
        if path == "achievements.json":
            return json.dumps({"unlocked": list(dict.fromkeys([*a["unlocked"], *b["unlocked"]]))}).encode()
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return new


class SyncUpload(BaseModel):
    files: dict[str, str] = Field(default_factory=dict, max_length=SYNC_MAX_FILES)
    delete: list[str] = Field(default_factory=list, max_length=SYNC_MAX_FILES)


@app.get("/sync")
def sync_download(user: str = Depends(current_user)):
    if not sync_limiter.allow(user):
        raise HTTPException(status_code=429, detail="Too many requests")
    with db() as conn:
        rows = conn.execute("SELECT path, data FROM user_files WHERE username = ?", (user,)).fetchall()
    return {"files": {path: base64.b64encode(data).decode("ascii") for path, data in rows}}


@app.put("/sync")
def sync_upload(body: SyncUpload, user: str = Depends(current_user)):
    if not sync_limiter.allow(user):
        raise HTTPException(status_code=429, detail="Too many requests")
    with db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        for path in body.delete:
            conn.execute("DELETE FROM user_files WHERE username = ? AND path = ?", (user, path))
        for path, encoded in body.files.items():
            if not SYNC_PATHS.fullmatch(path):
                continue  # ignored, so an odd local file can't block everything else
            try:
                data = base64.b64decode(encoded, validate=True)
            except ValueError:
                raise HTTPException(status_code=400, detail="Bad file data") from None
            row = conn.execute("SELECT data FROM user_files WHERE username = ? AND path = ?", (user, path)).fetchone()
            if row:
                data = merge_file(path, row[0], data)
            if len(data) > SYNC_MAX_FILE:
                continue
            conn.execute("INSERT OR REPLACE INTO user_files (username, path, data, updated) VALUES (?, ?, ?, ?)",
                         (user, path, data, now()))
        count, total = conn.execute("SELECT COUNT(*), COALESCE(SUM(LENGTH(data)), 0) FROM user_files "
                                    "WHERE username = ?", (user,)).fetchone()
        if count > SYNC_MAX_FILES or total > SYNC_MAX_TOTAL:
            raise HTTPException(status_code=413, detail="Cloud storage is full")
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Verified scores and leaderboards
# ---------------------------------------------------------------------------
class RunSubmission(BaseModel):
    player: str
    seed: int = Field(ge=0, lt=2**63)
    config: dict
    inputs: list[int] = Field(max_length=60000)
    day: Optional[str] = None
    sim_version: Optional[str] = None  # the client's rules fingerprint (see game.sim.sim_version)


def _board_where(mode: str, difficulty: str, day: Optional[str]):
    if day:
        return "verified = 1 AND day = ?", (day,)
    return "verified = 1 AND day IS NULL AND mode = ? AND difficulty = ?", (mode, difficulty)


@app.post("/scores/submit")
def submit_run(body: RunSubmission, request: Request, user: Optional[str] = Depends(optional_user)):
    """Re-simulate the run from its inputs; the *server-computed* score is what counts."""
    if not submit_limiter.allow(client_ip(request)):
        raise HTTPException(status_code=429, detail="Slow down")
    if body.sim_version is not None and body.sim_version != SIM_VERSION:
        # Never replay inputs under different rules: the result would be meaningless (and silently 0).
        raise HTTPException(status_code=409, detail={
            "error": "version_mismatch", "server_version": SIM_VERSION, "client_version": body.sim_version})
    player = clean_name(body.player)
    if account_exists(player) and user != player:
        raise HTTPException(status_code=401, detail="Sign in to submit scores under a registered name")

    cfg = sim.RunConfig.from_dict(body.config, seed=body.seed)

    day = None
    if body.day:
        try:
            day_date = date.fromisoformat(body.day)
        except ValueError:
            raise HTTPException(status_code=422, detail="Bad day") from None
        if abs((day_date - sim.utc_today()).days) > 1:
            raise HTTPException(status_code=422, detail="Daily challenge expired")
        if body.seed != sim.daily_seed(day_date) or cfg.difficulty != "Normal" or cfg.game_mode != "Classic":
            raise HTTPException(status_code=422, detail="Not the daily configuration")
        day = day_date.isoformat()

    if not verify_slots.acquire(blocking=False):
        raise HTTPException(status_code=503, detail="Verifier busy, retry shortly")
    try:
        result = sim.simulate(cfg, body.inputs, POWERUP_TYPES)
    finally:
        verify_slots.release()
    if not result.finished:
        raise HTTPException(status_code=422, detail="Run did not end")
    if result.points <= 0:
        return {"score": 0, "rank": None, "personal_best": False, "world_record": False, "sim_version": SIM_VERSION}

    where, params = _board_where(cfg.game_mode, cfg.difficulty, day)
    with db() as conn:
        prev_best = conn.execute(f"SELECT MAX(score) FROM scores WHERE {where} AND player = ?",
                                 (*params, player)).fetchone()[0] or 0
        top = conn.execute(f"SELECT MAX(score) FROM scores WHERE {where}", params).fetchone()[0] or 0
        conn.execute(
            "INSERT INTO scores (player, score, mode, difficulty, day, verified, steps, created_at) "
            "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
            (player, result.points, cfg.game_mode, cfg.difficulty, day, result.steps, now()),
        )
        rank = conn.execute(
            f"SELECT COUNT(*) FROM (SELECT player FROM scores WHERE {where} GROUP BY player HAVING MAX(score) > ?)",
            (*params, result.points),
        ).fetchone()[0] + 1
    return {"score": result.points, "rank": rank, "sim_version": SIM_VERSION,
            "personal_best": result.points > prev_best, "world_record": result.points > top}


@app.get("/leaderboard")
def leaderboard(mode: str = "Classic", difficulty: str = "Normal", day: Optional[str] = None,
                limit: int = Query(default=15, ge=1, le=100)):
    if mode not in sim.GAME_MODES or difficulty not in sim.DIFFICULTIES:
        raise HTTPException(status_code=400, detail="Unknown category")
    where, params = _board_where(mode, difficulty, day)
    with db() as conn:
        rows = conn.execute(
            f"SELECT player, MAX(score) AS best FROM scores WHERE {where} "
            "GROUP BY player ORDER BY best DESC, MIN(created_at) ASC LIMIT ?",
            (*params, limit),
        ).fetchall()
    return [{"player": r[0], "score": r[1]} for r in rows]


@app.post("/submit")
def legacy_submit():
    raise HTTPException(status_code=410, detail="Update the game: scores are now verified from replays")


# ---------------------------------------------------------------------------
# Friends, chat, notifications
# ---------------------------------------------------------------------------
def add_notification(username: str, kind: str, payload: str) -> None:
    with db() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO notifications (username, kind, payload, created_at, read_at) VALUES (?, ?, ?, ?, NULL)",
            (username, kind, payload, now()))


def friends_of(username: str) -> list[str]:
    with db() as conn:
        return [r[0] for r in conn.execute("SELECT user_b FROM friendships WHERE user_a = ?", (username,))]


def are_friends(a: str, b: str) -> bool:
    return a != b and b in friends_of(a)


class FriendRequestIn(BaseModel):
    target: str
    message: Optional[str] = Field(default=None, max_length=200)


class RequesterIn(BaseModel):
    requester: str


class FriendIn(BaseModel):
    friend: str


class ChatIn(BaseModel):
    recipient: str
    message: str = Field(min_length=1, max_length=500)


class NotificationIn(BaseModel):
    notification_id: Optional[int] = None


@app.post("/friends/request")
def request_friend(req: FriendRequestIn, user: str = Depends(current_user)):
    target = req.target.strip()
    if target == user:
        raise HTTPException(status_code=400, detail="Cannot friend yourself")
    if not account_exists(target):
        raise HTTPException(status_code=404, detail="No such account")
    if are_friends(user, target):
        raise HTTPException(status_code=400, detail="Already friends")
    with db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO friend_requests (requester, target, message, status, created_at) "
            "VALUES (?, ?, ?, 'pending', ?)", (user, target, req.message or "", now()))
    add_notification(target, "friend_request", f"{user} sent you a friend request")
    return {"status": "pending"}


def _resolve_request(requester: str, user: str, status: str) -> None:
    with db() as conn:
        row = conn.execute("SELECT status FROM friend_requests WHERE requester = ? AND target = ?",
                           (requester, user)).fetchone()
        if not row or row[0] != "pending":
            raise HTTPException(status_code=404, detail="Friend request not found")
        conn.execute("UPDATE friend_requests SET status = ? WHERE requester = ? AND target = ?",
                     (status, requester, user))
        if status == "accepted":
            for a, b in ((requester, user), (user, requester)):
                conn.execute("INSERT OR IGNORE INTO friendships (user_a, user_b, created_at) VALUES (?, ?, ?)",
                             (a, b, now()))


@app.post("/friends/accept")
def accept_friend(req: RequesterIn, user: str = Depends(current_user)):
    _resolve_request(req.requester, user, "accepted")
    return {"status": "accepted"}


@app.post("/friends/reject")
def reject_friend(req: RequesterIn, user: str = Depends(current_user)):
    _resolve_request(req.requester, user, "rejected")
    return {"status": "rejected"}


@app.get("/friends/requests")
def list_pending_requests(user: str = Depends(current_user)):
    with db() as conn:
        rows = conn.execute(
            "SELECT requester, message, created_at FROM friend_requests "
            "WHERE target = ? AND status = 'pending' ORDER BY created_at DESC", (user,)).fetchall()
    return [{"requester": r[0], "message": r[1], "created_at": r[2]} for r in rows]


@app.post("/friends/remove")
def remove_friend(req: FriendIn, user: str = Depends(current_user)):
    with db() as conn:
        conn.execute("DELETE FROM friendships WHERE (user_a = ? AND user_b = ?) OR (user_a = ? AND user_b = ?)",
                     (user, req.friend, req.friend, user))
    return {"status": "removed"}


@app.get("/friends")
def list_friends(user: str = Depends(current_user)):
    return [{"friend": f} for f in friends_of(user)]


@app.post("/chat/send")
def send_chat(msg: ChatIn, user: str = Depends(current_user)):
    if not chat_limiter.allow(user):
        raise HTTPException(status_code=429, detail="Slow down")
    if not are_friends(user, msg.recipient):
        raise HTTPException(status_code=403, detail="You can only chat with friends")
    with db() as conn:
        conn.execute("INSERT INTO chat_messages (sender, recipient, message, created_at) VALUES (?, ?, ?, ?)",
                     (user, msg.recipient, msg.message, now()))
    add_notification(msg.recipient, "chat", f"{user}: {msg.message}")
    return {"status": "sent"}


@app.get("/chat")
def list_chat(user: str = Depends(current_user)):
    with db() as conn:
        rows = conn.execute(
            "SELECT sender, recipient, message, created_at FROM chat_messages "
            "WHERE recipient = ? OR sender = ? ORDER BY created_at DESC LIMIT 100", (user, user)).fetchall()
    return [{"sender": r[0], "recipient": r[1], "message": r[2], "created_at": r[3]} for r in rows]


@app.get("/notifications")
def list_notifications(user: str = Depends(current_user)):
    with db() as conn:
        rows = conn.execute(
            "SELECT id, kind, payload, created_at FROM notifications "
            "WHERE username = ? AND read_at IS NULL ORDER BY created_at DESC", (user,)).fetchall()
    return [{"id": r[0], "kind": r[1], "payload": r[2], "created_at": r[3]} for r in rows]


@app.post("/notifications/read")
def mark_notifications_read(payload: NotificationIn, user: str = Depends(current_user)):
    with db() as conn:
        if payload.notification_id is not None:
            conn.execute("UPDATE notifications SET read_at = ? WHERE username = ? AND id = ?",
                         (now(), user, payload.notification_id))
        else:
            conn.execute("UPDATE notifications SET read_at = ? WHERE username = ?", (now(), user))
    return {"status": "ok"}


def _host_rows(where: str = "", params: tuple = ()):
    with db() as conn:
        rows = conn.execute(
            "SELECT owner, host_name, external_ip, port, description, updated_at, session_id FROM hosts "
            f"{where} ORDER BY updated_at DESC", params).fetchall()
    return [{"owner": r[0], "host_name": r[1], "external_ip": r[2], "port": r[3],
             "description": r[4], "updated_at": r[5], "session_id": r[6]} for r in rows]


@app.get("/hosts/list")
def list_hosts(_user: str = Depends(current_user)):
    return _host_rows()


@app.get("/hosts/friends")
def list_friend_hosts(user: str = Depends(current_user)):
    friends = friends_of(user)
    if not friends:
        return []
    return _host_rows(f"WHERE owner IN ({','.join('?' * len(friends))})", tuple(friends))


# ---------------------------------------------------------------------------
# Online players and game invites
# ---------------------------------------------------------------------------
class InviteIn(BaseModel):
    target: str


class InviteResponse(BaseModel):
    id: int
    accept: bool


def _live_session_of(owner: str) -> Optional[str]:
    """The id of ``owner``'s open lobby, if they are hosting one right now."""
    with db() as conn:
        row = conn.execute("SELECT session_id FROM hosts WHERE owner = ?", (owner,)).fetchone()
    session = multiplayer_sessions.get(row[0]) if row and row[0] else None
    return session.session_id if session is not None and session.running else None


def _pending_invites(user: str) -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            "SELECT id, sender, session_id, created_at FROM game_invites "
            "WHERE target = ? AND status = 'pending' AND created_at > ? ORDER BY created_at DESC",
            (user, now() - INVITE_TTL)).fetchall()
    live = []
    for invite_id, sender, session_id, created in rows:
        session = multiplayer_sessions.get(session_id)
        if session is not None and session.running:
            live.append({"id": invite_id, "sender": sender, "session_id": session_id, "created_at": created})
    return live


@app.get("/lobby/state")
def lobby_state(user: str = Depends(current_user)):
    """Heartbeat + everything the main menu shows: who is online, pending friend requests and game invites."""
    presence[user] = time.time()
    friends = set(friends_of(user))
    with db() as conn:
        incoming = {r[0] for r in conn.execute(
            "SELECT requester FROM friend_requests WHERE target = ? AND status = 'pending'", (user,))}
        outgoing = {r[0] for r in conn.execute(
            "SELECT target FROM friend_requests WHERE requester = ? AND status = 'pending'", (user,))}
        hosting = dict(conn.execute("SELECT owner, session_id FROM hosts WHERE session_id IS NOT NULL").fetchall())
    players = [{"name": name, "friend": name in friends, "hosting": name in hosting,
                "playing": name in live_runs and live_runs[name].run is not None,   # anyone may watch
                # only friends get to see the lobby's id (to watch it); others join through invites or open lobbies
                "session": hosting[name] if name in friends and name in hosting else None,
                "incoming": name in incoming, "requested": name in outgoing,
                "skin": user_skins.get(name, ("", ""))[0]}
               for name in online_users() if name != user]
    players.sort(key=lambda p: (not p["friend"], not p["incoming"], str(p["name"]).lower()))
    with db() as conn:
        requests = [{"requester": r[0], "message": r[1], "created_at": r[2]} for r in conn.execute(
            "SELECT requester, message, created_at FROM friend_requests "
            "WHERE target = ? AND status = 'pending' ORDER BY created_at DESC", (user,))]
    return {"players": players, "requests": requests, "invites": _pending_invites(user),
            "me": {"skin": user_skins.get(user, ("", ""))[0]}}


class SkinIn(BaseModel):
    data: str


@app.put("/me/skin")
def put_skin(body: SkinIn, user: str = Depends(current_user)):
    """Our potato, shown to everybody who is online (a tiny PNG, only relayed, never decoded here)."""
    if not _valid_skin(body.data):
        raise HTTPException(status_code=400, detail="Invalid skin")
    short = hashlib.sha1(body.data.encode("ascii")).hexdigest()[:10]
    user_skins[user] = (short, body.data)
    return {"skin": short}


@app.get("/players/{name}/skin")
def get_skin(name: str, user: str = Depends(current_user)):
    entry = user_skins.get(name)
    if entry is None or name not in presence:
        raise HTTPException(status_code=404, detail="No skin")
    return {"skin": entry[0], "data": entry[1]}


@app.post("/invites")
def send_invite(body: InviteIn, user: str = Depends(current_user)):
    target = body.target.strip()
    if not are_friends(user, target):
        raise HTTPException(status_code=403, detail="You can only invite friends")
    session_id = _live_session_of(user)
    if session_id is None:
        raise HTTPException(status_code=409, detail="You are not hosting a game")
    with db() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO game_invites (sender, target, session_id, status, created_at) "
            "VALUES (?, ?, ?, 'pending', ?)", (user, target, session_id, now()))
    return {"status": "sent"}


@app.post("/invites/respond")
def respond_invite(body: InviteResponse, user: str = Depends(current_user)):
    with db() as conn:
        row = conn.execute("SELECT session_id, status FROM game_invites WHERE id = ? AND target = ?",
                           (body.id, user)).fetchone()
        if not row or row[1] != "pending":
            raise HTTPException(status_code=404, detail="Invite not found")
        conn.execute("UPDATE game_invites SET status = ? WHERE id = ?",
                     ("accepted" if body.accept else "declined", body.id))
    if not body.accept:
        return {"status": "declined"}
    session = multiplayer_sessions.get(row[0])
    if session is None or not session.running:
        raise HTTPException(status_code=410, detail="That game has ended")
    return {"status": "accepted", "session_id": row[0]}


# ---------------------------------------------------------------------------
# Multiplayer lobbies
# ---------------------------------------------------------------------------
def _finite(value, lo: float, hi: float) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) and lo <= value <= hi else None


def _valid_skin(data) -> bool:
    """A skin is a base64 PNG, small in bytes and in pixels (it is only relayed, never decoded here)."""
    if not isinstance(data, str) or len(data) > MAX_SKIN_BYTES * 4 // 3 + 8:
        return False
    try:
        raw = base64.b64decode(data, validate=True)
    except (ValueError, binascii.Error):
        return False
    if not 33 <= len(raw) <= MAX_SKIN_BYTES or raw[:8] != b"\x89PNG\r\n\x1a\n" or raw[12:16] != b"IHDR":
        return False
    width, height = struct.unpack(">II", raw[16:24])
    return 0 < width <= MAX_SKIN_DIM and 0 < height <= MAX_SKIN_DIM


class MultiplayerSession:
    MAX_PACKETS_PER_SECOND = 80
    MAX_SCORE_STEP = 40
    SKIN_COOLDOWN = 2.0

    def __init__(self, session_id: str, owner: str, admin_key: str, public: bool = True):
        self.session_id = session_id
        self.owner = owner
        self.admin_key = admin_key
        self.public = public                   # listed under "Open lobbies"; private ones need a code, link or invite
        self.spectators: set = set()           # watch-only sockets: get everything broadcast, count as nobody
        self.current_seed = int(time.time() * 1000)
        self.connections: dict = {}
        self.players: dict[str, dict] = {}
        self.packet_times: dict = {}
        self.round_id = 0  # bumped on every start; updates from an earlier round are ignored (see _apply_update)
        self.skins: dict[str, str] = {}        # player id -> base64 PNG (relayed on change, not in every state update)
        self.skin_times: dict[str, float] = {}
        self.running = True
        self.dirty = True
        self.last_broadcast = 0.0
        self.empty_since = time.monotonic()
        self.task: Optional[asyncio.Task] = None
        self.mode = "classic"
        self.contenders: set = set()          # Rising Oil: who started the round that is still undecided
        self.match_over = False
        self.sabotage_times: dict = {}

    # --- lifecycle ---
    async def run(self) -> None:
        """Broadcast state at up to 30 Hz, but only when something changed (plus a heartbeat)."""
        try:
            while self.running:
                await asyncio.sleep(1 / 30)
                t = time.monotonic()
                if self.connections:
                    self.empty_since = t
                elif t - self.empty_since > SESSION_IDLE_SECONDS:
                    break
                await self.check_round()
                if self.connections and self._all_ready():  # e.g. the last player who was not ready just left
                    await self.start_game()
                if self.connections and (self.dirty or t - self.last_broadcast > 2.0):
                    self.dirty = False
                    self.last_broadcast = t
                    await self.broadcast({"type": "state_update", "mode": self.mode, "public": self.public,
                                          "players": list(self.players.values())})
        finally:
            self.running = False
            close_session(self.session_id)

    def audience(self, exclude=None) -> list:
        """Everyone who hears broadcasts: the players, then the spectators."""
        return [ws for ws in [*self.connections, *self.spectators] if ws is not exclude]

    async def broadcast(self, packet: dict) -> None:
        for websocket in self.audience():
            try:
                await websocket.send_json(packet)
            except Exception:
                self.remove_player(websocket)

    async def send(self, websocket, packet: dict) -> None:
        await websocket.send_json(packet)

    # --- players ---
    def add_player(self, websocket) -> Optional[str]:
        if len(self.connections) >= MAX_PLAYERS_PER_SESSION:
            return None
        player_id = str(uuid.uuid4())
        self.connections[websocket] = player_id
        self.packet_times[websocket] = deque()
        # ``dist`` is how far the player has travelled through the (shared-seed) world, in px: everyone is drawn at
        # their real place in the world, so a speed boost makes someone pull ahead instead of desyncing them.
        # ``in_round`` is False for someone who joined mid-round and is waiting for the next one.
        self.players[player_id] = {"id": player_id, "name": "Unknown", "x": 100, "y": -1000, "rot": 0,
                                   "dist": -sim.START_SCROLL, "alive": True, "ready": False, "score": 0,
                                   "is_admin": False, "in_round": False, "wins": 0,
                                   "oil": oil.OIL_START}
        self.dirty = True
        return player_id

    def add_spectator(self, websocket) -> bool:
        if len(self.spectators) >= MAX_SPECTATORS:
            return False
        self.spectators.add(websocket)
        return True

    def in_progress(self) -> bool:
        """A round is running right now, so somebody arriving now can't just start playing with everyone."""
        if self.mode == "oil":
            return self.join_dist() is not None
        return any(p["in_round"] and p["alive"] for p in self.players.values())

    def join_dist(self) -> Optional[float]:
        """Rising Oil: the height a latecomer starts at, the average of the potatoes still climbing."""
        if self.mode != "oil" or not self.contenders:
            return None
        heights = [p["dist"] for pid, p in self.players.items() if pid in self.contenders and p["alive"]]
        return sum(heights) / len(heights) if heights else None

    def admit_late(self, player_id: str, height: float) -> None:
        """Put somebody who arrived during a Rising Oil round into it, at ``height``."""
        player = self.players.get(player_id)
        if player is None:
            return
        score = max(0, int(height // oil.PX_PER_METRE) - LATE_JOIN_SCORE_SLACK)
        player.update(in_round=True, alive=True, ready=False, dist=height, score=score, oil=height + oil.OIL_START)
        self.contenders.add(player_id)
        self.dirty = True

    def remove_player(self, websocket) -> None:
        self.spectators.discard(websocket)
        player_id = self.connections.pop(websocket, None)
        self.packet_times.pop(websocket, None)
        if player_id is not None:
            self.players.pop(player_id, None)
            self.skins.pop(player_id, None)
            self.skin_times.pop(player_id, None)
            self.dirty = True

    def _rate_ok(self, websocket) -> bool:
        times = self.packet_times.get(websocket)
        if times is None:
            return False
        t = time.monotonic()
        while times and t - times[0] > 1.0:
            times.popleft()
        if len(times) >= self.MAX_PACKETS_PER_SECOND:
            return False
        times.append(t)
        return True

    async def process_packet(self, websocket, packet) -> None:
        if not isinstance(packet, dict) or not self._rate_ok(websocket):
            return
        player_id = self.connections.get(websocket)
        player = self.players.get(player_id) if player_id else None
        if not player:
            return
        kind = packet.get("type")

        if kind == "join":
            name = str(packet.get("name", "Player")).strip()
            player["name"] = name[:MAX_NAME_LEN] if name and name.isprintable() else "Player"
            key = packet.get("admin_key")
            player["is_admin"] = isinstance(key, str) and hmac.compare_digest(key, self.admin_key)
            self.dirty = True
            for other_id, data in list(self.skins.items()):  # catch the newcomer up on everyone's potato
                if other_id != player_id:
                    await self.send(websocket, {"type": "skin", "id": other_id, "data": data})
        elif kind == "update":
            self._apply_update(player, packet)
        elif kind == "skin":
            await self._apply_skin(websocket, player_id, packet.get("data"))
        elif kind == "ready":
            player["ready"] = bool(packet.get("ready", True))
            self.dirty = True
            if self._all_ready():
                await self.start_game()
        elif kind == "admin_mode" and player["is_admin"]:
            mode = packet.get("mode")
            if mode in ("classic", "oil") and mode != self.mode:
                self.mode, self.contenders, self.match_over, self.dirty = mode, set(), False, True
                for other in self.players.values():
                    other["wins"] = 0
        elif kind == "admin_public" and player["is_admin"]:
            self.public = bool(packet.get("public", True))
            self.dirty = True
        elif kind == "sabotage":
            await self._sabotage(websocket, player, packet.get("kind"))
        elif kind == "admin_start" and player["is_admin"]:
            await self.start_game()
        elif kind == "admin_kick" and player["is_admin"]:
            target_id = packet.get("target_id")
            if not isinstance(target_id, str):
                return
            for target_socket, target_player_id in list(self.connections.items()):
                if target_player_id == target_id and target_socket is not websocket:
                    await self.send(target_socket, {"type": "kicked"})
                    self.remove_player(target_socket)
                    await target_socket.close()
                    break

    async def _sabotage(self, websocket, player: dict, kind) -> None:
        now = time.monotonic()
        if (self.mode != "oil" or kind not in ("grease", "ink", "surge") or player["id"] not in self.contenders
                or not player["alive"] or now - self.sabotage_times.get(player["id"], -1e9) < 1.0):
            return
        self.sabotage_times[player["id"]] = now
        for other in list(self.connections):
            if other is not websocket:
                try:
                    await self.send(other, {"type": "sabotage", "kind": kind})
                except Exception:
                    self.remove_player(other)

    async def check_round(self) -> None:
        """Rising Oil: the last potato out of the oil takes the round; three rounds take the match."""
        if len(self.contenders) < 2:
            return
        present = [p for pid, p in self.players.items() if pid in self.contenders]
        alive = [p for p in present if p["alive"]]
        if len(alive) > 1:
            return
        self.contenders = set()
        if not present:
            return
        winner = alive[0] if alive else max(present, key=lambda p: p["dist"])
        winner["wins"] += 1
        self.match_over = winner["wins"] >= 3
        self.dirty = True
        await self.broadcast({"type": "round_over", "winner": winner["id"], "match": self.match_over})

    def _all_ready(self) -> bool:
        """Everyone who is in the current round is ready (players still waiting to join the next one don't block)."""
        group = [p for p in self.players.values() if p["in_round"]] or list(self.players.values())
        return bool(group) and all(p["ready"] for p in group)

    async def _apply_skin(self, websocket, player_id: Optional[str], data) -> None:
        now = time.monotonic()
        if player_id is None or not _valid_skin(data) or self.skins.get(player_id) == data:
            return
        if now - self.skin_times.get(player_id, -1e9) < self.SKIN_COOLDOWN:
            return
        self.skin_times[player_id] = now
        self.skins[player_id] = data
        for other_socket in self.audience(exclude=websocket):
            try:
                await self.send(other_socket, {"type": "skin", "id": player_id, "data": data})
            except Exception:
                self.remove_player(other_socket)

    def _apply_update(self, player: dict, packet: dict) -> None:
        x = _finite(packet.get("x"), 0, sim.WIDTH)
        y = _finite(packet.get("y"), -300, sim.HEIGHT + 500)
        rot = _finite(packet.get("rot"), -720, 720)
        if x is None or y is None or rot is None:
            return
        if packet.get("round", self.round_id) != self.round_id:
            return  # a late packet from the previous round (e.g. a dead player's "alive: false") must not count
        player.update(x=x, y=y, rot=rot)
        dist = _finite(packet.get("dist"), -sim.START_SCROLL * 2, MAX_WORLD_DIST)
        if dist is not None:
            player["dist"] = dist
        surface = _finite(packet.get("oil"), oil.OIL_START, MAX_WORLD_DIST)
        if surface is not None:
            player["oil"] = surface   # Rising Oil: every potato has its own oil; whoever watches them draws it
        alive = packet.get("alive")
        if alive is False:
            player["alive"] = False
        score = packet.get("score")
        if isinstance(score, int) and not isinstance(score, bool):
            if player["score"] <= score <= min(100000, player["score"] + self.MAX_SCORE_STEP):
                player["score"] = score
        self.dirty = True

    async def start_game(self) -> None:
        self.current_seed = int(time.time() * 1000)
        self.round_id += 1
        for player in self.players.values():
            start = 0 if self.mode == "oil" else -sim.START_SCROLL
            player.update(ready=False, alive=True, score=0, dist=start, in_round=True, oil=oil.OIL_START)
            if self.match_over:
                player["wins"] = 0
        self.match_over = False
        self.contenders = set(self.players) if self.mode == "oil" else set()
        self.dirty = True
        await self.broadcast({"type": "start_game", "seed": self.current_seed, "round": self.round_id,
                              "mode": self.mode})


multiplayer_sessions: dict[str, MultiplayerSession] = {}


def close_session(session_id: str) -> None:
    """Stop a lobby and remove it from the host directory."""
    session = multiplayer_sessions.pop(session_id, None)
    if session:
        session.running = False
    with db() as conn:
        conn.execute("DELETE FROM hosts WHERE session_id = ?", (session_id,))


class SessionIn(BaseModel):
    owner: str = Field(max_length=64)
    host_name: str = Field(max_length=64)
    description: Optional[str] = Field(default="Skakavi Krompir host", max_length=120)
    public: bool = True


class SessionEnd(BaseModel):
    session_id: str
    admin_key: str


# ----- live solo games: seed + inputs, which watchers re-simulate ------------------------------------
MAX_LIVE_STEPS = 60 * 60 * 60   # an hour
MAX_LIVE_WATCHERS = 50
MAX_LIVE_MESSAGE = 20_000


class LiveRun:
    def __init__(self) -> None:
        self.run: Optional[dict] = None
        self.watchers: set[asyncio.Queue] = set()
        self.replaced = False
        self.clear()

    def clear(self) -> None:
        self.steps = 0
        self.jumps: list[int] = []
        self.moves: list[list[int]] = []
        self.ended = False

    def publish(self, message: dict) -> None:
        for box in list(self.watchers):
            if box.full():   # too slow to keep up: cut it loose
                self.watchers.discard(box)
                box.get_nowait()
                box.put_nowait(None)
            else:
                box.put_nowait(message)

    def snapshot(self) -> list[dict]:
        """What somebody who starts watching now needs."""
        if self.run is None:
            return []
        out: list[dict] = [{"type": "start", "run": self.run},
               {"type": "ticks", "steps": self.steps, "jumps": list(self.jumps), "moves": list(self.moves)}]
        return out + ([{"type": "end"}] if self.ended else [])

    def handle(self, message: dict) -> None:
        """One message from the player; anything malformed is ignored."""
        kind = message.get("type")
        if kind == "start":
            run = message.get("run")
            if not isinstance(run, dict) or run.get("mode") not in ("classic", "oil") or not isinstance(
                    run.get("seed"), int) or len(json.dumps(run)) > 1000:
                return
            self.clear()
            self.run = run
            self.publish({"type": "start", "run": run})
        elif self.run is None or self.ended:
            return
        elif kind == "end":
            self.ended = True
            self.publish({"type": "end"})
        elif kind == "ticks":
            steps, jumps, moves = message.get("steps"), message.get("jumps"), message.get("moves")
            if not (type(steps) is int and self.steps < steps <= MAX_LIVE_STEPS and isinstance(jumps, list)
                    and isinstance(moves, list)):
                return

            def fresh(i: Any) -> bool:
                return type(i) is int and self.steps <= i < steps

            if not (all(fresh(i) for i in jumps) and all(
                    isinstance(m, list) and len(m) == 2 and fresh(m[0]) and m[1] in (-1, 0, 1) for m in moves)):
                return
            self.steps = steps
            self.jumps += jumps
            self.moves += moves
            self.publish({"type": "ticks", "steps": steps, "jumps": jumps, "moves": moves})


async def _live_hello(websocket: WebSocket) -> tuple[Optional[str], dict]:
    """Accept, and read the first message: ``(signed-in user or None, message)``."""
    await websocket.accept()
    hello = json.loads(await asyncio.wait_for(websocket.receive_text(), 10))
    token = hello.get("token") if isinstance(hello, dict) else None
    user = user_from_header(f"Bearer {token}") if isinstance(token, str) else None
    if not user:
        await websocket.close(code=1008)
    return user, hello if isinstance(hello, dict) else {}


@app.websocket("/live/publish")
async def live_publish(websocket: WebSocket):
    try:
        user, _ = await _live_hello(websocket)
    except Exception:
        return
    if not user:
        return
    old = live_runs.get(user)
    mine = LiveRun()
    if old:   # the same account started elsewhere: its watchers follow the new game
        old.replaced = True
        mine.watchers = old.watchers
    live_runs[user] = mine
    try:
        while not mine.replaced:
            text = await websocket.receive_text()
            if len(text) > MAX_LIVE_MESSAGE:
                break
            message = json.loads(text)
            if isinstance(message, dict):
                presence[user] = time.time()
                mine.handle(message)
    except Exception:
        pass   # disconnected or nonsense: either way the game is over
    finally:
        if live_runs.get(user) is mine:
            live_runs.pop(user)
            mine.publish({"type": "gone"})


@app.websocket("/live/watch")
async def live_watch(websocket: WebSocket):
    try:
        user, hello = await _live_hello(websocket)
    except Exception:
        return
    if not user:
        return
    name = str(hello.get("name"))
    target = live_runs.get(name)
    if target is None or len(target.watchers) >= MAX_LIVE_WATCHERS:
        await websocket.send_text(json.dumps({"type": "gone"}))
        await websocket.close()
        return
    box: asyncio.Queue = asyncio.Queue(maxsize=200)
    for message in target.snapshot():
        box.put_nowait(message)
    target.watchers.add(box)

    async def forward() -> None:
        while (message := await box.get()) is not None:
            await websocket.send_text(json.dumps(message))
            if message["type"] == "gone":
                return

    async def until_closed() -> None:
        while True:
            await websocket.receive_text()

    tasks = [asyncio.create_task(forward()), asyncio.create_task(until_closed())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        current = live_runs.get(name)
        if current:
            current.watchers.discard(box)
        try:
            await websocket.close()
        except Exception:
            pass


@app.post("/multiplayer/sessions")
async def create_multiplayer_session(body: SessionIn, request: Request, user: Optional[str] = Depends(optional_user)):
    if not session_limiter.allow(client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many lobbies")
    if len(multiplayer_sessions) >= MAX_SESSIONS:
        raise HTTPException(status_code=503, detail="Server is full")
    owner = user or clean_name(body.owner)
    session_id, admin_key = str(uuid.uuid4()), secrets.token_urlsafe(16)

    if user:  # signed-in hosts are listed for their friends; one lobby per account
        with db() as conn:
            row = conn.execute("SELECT session_id FROM hosts WHERE owner = ?", (user,)).fetchone()
        if row and row[0]:
            close_session(row[0])
        with db() as conn:
            conn.execute(
                "INSERT INTO hosts (owner, host_name, external_ip, port, description, updated_at, session_id) "
                "VALUES (?, ?, 'server', 443, ?, ?, ?) ON CONFLICT(owner) DO UPDATE SET "
                "host_name = excluded.host_name, description = excluded.description, "
                "updated_at = excluded.updated_at, session_id = excluded.session_id",
                (user, body.host_name.strip()[:64] or f"{user}'s host", body.description, now(), session_id))

    session = MultiplayerSession(session_id, owner, admin_key, public=body.public)
    session.task = asyncio.create_task(session.run())
    multiplayer_sessions[session_id] = session
    return {"session_id": session_id, "admin_key": admin_key}


@app.get("/lobbies/open")
def open_lobbies(request: Request):
    """Public lobbies that somebody can join right now (no account needed), fullest first."""
    if not lobby_list_limiter.allow(client_ip(request)):
        raise HTTPException(status_code=429, detail="Too many requests")
    rows: list[dict] = []
    for session in multiplayer_sessions.values():
        count = len(session.connections)
        if session.running and session.public and 0 < count < MAX_PLAYERS_PER_SESSION:
            rows.append({"session_id": session.session_id, "host": session.owner, "players": count,
                         "max_players": MAX_PLAYERS_PER_SESSION, "mode": session.mode,
                         "in_progress": session.in_progress()})
    rows.sort(key=lambda row: (-int(row["players"]), str(row["host"]).lower()))
    return rows


@app.post("/multiplayer/sessions/end")
def end_multiplayer_session(body: SessionEnd):
    session = multiplayer_sessions.get(body.session_id)
    if not session or not hmac.compare_digest(body.admin_key, session.admin_key):
        raise HTTPException(status_code=403, detail="Not the session admin")
    close_session(body.session_id)
    return {"status": "ok"}


@app.websocket("/multiplayer/ws/{session_id}")
async def multiplayer_websocket(websocket: WebSocket, session_id: str, spectate: int = 0):
    session = multiplayer_sessions.get(session_id)
    if not session or not session.running:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    if spectate:  # a watcher: gets the welcome packet, everyone's potatoes and every broadcast, and sends nothing
        if not session.add_spectator(websocket):
            await websocket.close(code=1013)
            return
        await session.send(websocket, {"type": "welcome", "id": str(uuid.uuid4()), "seed": session.current_seed,
                                        "round": session.round_id, "protocol": MP_PROTOCOL, "mode": session.mode,
                                        "spectator": True, "in_progress": session.in_progress()})
        try:
            for other_id, data in list(session.skins.items()):
                await session.send(websocket, {"type": "skin", "id": other_id, "data": data})
            while True:
                await websocket.receive_text()  # nothing a watcher says matters; this just notices the disconnect
        except (WebSocketDisconnect, RuntimeError):
            pass
        except Exception:
            pass
        finally:
            session.remove_player(websocket)
        return
    join_height = session.join_dist()   # Rising Oil: arrive in the middle of the round, at the average height
    in_progress = session.in_progress()
    player_id = session.add_player(websocket)
    if player_id is None:
        await websocket.close(code=1013)
        return
    if join_height is not None:
        session.admit_late(player_id, join_height)
    await session.send(websocket, {"type": "welcome", "id": player_id, "seed": session.current_seed,
                                    "round": session.round_id, "protocol": MP_PROTOCOL,
                                    "mode": session.mode, "in_progress": in_progress, "join_dist": join_height})
    try:
        while True:
            text = await websocket.receive_text()
            if len(text) > MAX_TEXT and not (
                    len(text) <= MAX_SKIN_TEXT and text[:24].replace(" ", "").startswith('{"type":"skin"')):
                continue
            try:
                packet = json.loads(text)
            except ValueError:
                continue
            await session.process_packet(websocket, packet)
    except (WebSocketDisconnect, RuntimeError):
        pass
    except Exception:
        pass
    finally:
        session.remove_player(websocket)


RELEASE_URL = "https://api.github.com/repos/Pavle012/Skakavi-krompir/releases/latest"
RELEASE_TTL = 900  # GitHub allows 60 anonymous requests an hour; players must not each use one up
_release_cache: dict = {"at": 0.0, "data": None}


def fetch_release() -> dict:
    request = urllib.request.Request(RELEASE_URL, headers={"User-Agent": "skakavi-server"})
    with urllib.request.urlopen(request, timeout=10) as response:
        raw = json.load(response)
    return {"tag": raw["tag_name"], "assets": [
        {"name": a["name"], "size": a["size"], "url": a["browser_download_url"]} for a in raw["assets"]]}


@app.get("/release")
def latest_release():
    """The latest desktop release, for the web version's download button."""
    if time.monotonic() - _release_cache["at"] > RELEASE_TTL or not _release_cache["at"]:
        try:
            _release_cache["data"] = fetch_release()
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"Could not fetch the latest release: {exc}", flush=True)
        _release_cache["at"] = time.monotonic()  # failures wait too, so GitHub isn't hammered
    if not _release_cache["data"]:
        raise HTTPException(status_code=502, detail="Release information unavailable")
    return _release_cache["data"]


@app.get("/health")
def health():
    return {"status": "ok", "sessions": len(multiplayer_sessions), "sim_version": SIM_VERSION,
            "mp_protocol": MP_PROTOCOL, "web_url": WEB_URL}
