"""Client for the Skakavi Krompir online service (accounts, friends, chat, scores).

Accounts are optional: guests can play, post verified scores and host or join
lobbies, but friends/chat need a signed-in account.  Signing in returns a
session token that is sent with every authenticated request.
"""

import base64
import binascii
import hashlib
import json
import os
import re
import urllib.parse
from typing import Any, Optional

from shared import dependencies, web

if not web.IS_WEB:  # not available (or needed) in the browser
    import requests

# The web build is served by server.py itself, so it talks to wherever it was loaded from
# (the Android app carries the address with it).
DIRECTORY_URL = web.api_base() if web.IS_WEB else "https://dragon-honest-directly.ngrok-free.app"
TIMEOUT = 6

_token: Optional[str] = None
_username: Optional[str] = None

# Results of login()/register()
AUTH_OK = "ok"
AUTH_UNKNOWN = "unknown"          # login: no such account
AUTH_BAD_PASSWORD = "bad_password"
AUTH_EXISTS = "exists"            # register: name already taken
AUTH_RATE_LIMITED = "rate_limited"
AUTH_INVALID = "invalid"
AUTH_ERROR = "error"              # server unreachable / unexpected response


def _url(path: str) -> str:
    return DIRECTORY_URL.rstrip("/") + path


# ---------------------------------------------------------------------------
# Session handling
# ---------------------------------------------------------------------------
def set_session(username: str, token: str) -> None:
    global _token, _username
    _token, _username = token, username


def clear_session() -> None:
    global _token, _username
    _token = _username = None


def forget_login() -> None:
    """Remove the remembered login from this device."""
    clear_session()
    if web.IS_WEB:
        web.js().remove(_WEB_KEY)
        return
    try:
        os.remove(_session_path())
    except OSError:
        pass


def current_user() -> Optional[str]:
    return _username if _token else None


def auth_token() -> Optional[str]:
    """For websockets, which send it as their first message."""
    return _token


def is_signed_in() -> bool:
    return bool(_token)


_WEB_KEY = "skakavi-login"


def _session_path() -> str:
    return os.path.join(dependencies.get_device_dir(), "session.json")


def remembered_login() -> dict:
    """``{"name": ..., "username": ..., "token": ...}`` as saved on this device (empty if none)."""
    try:
        if web.IS_WEB:
            raw = str(web.js().get(_WEB_KEY))
        else:
            with open(_session_path(), encoding="utf-8") as fh:
                raw = fh.read()
        data = json.loads(raw)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_session(name: Optional[str] = None) -> None:
    """Remember the player's name and, when signed in, the session token."""
    data = {"name": name or remembered_login().get("name") or _username}
    if _token:
        data.update(username=_username, token=_token)
    if web.IS_WEB:
        web.js().set(_WEB_KEY, json.dumps(data))
        return
    try:
        with open(_session_path(), "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.chmod(_session_path(), 0o600)
    except OSError:
        pass


def restore_session(username: str) -> bool:
    """Reuse the saved token, unless the server rejects it (being offline keeps it)."""
    data = remembered_login()
    if data.get("username") != username or not data.get("token"):
        return False
    set_session(username, data["token"])
    status, _ = _request("GET", "/auth/me")
    if status == 401:
        forget_login()
        return False
    return True


# ---------------------------------------------------------------------------
# HTTP helpers
# ---------------------------------------------------------------------------
def _request(method: str, path: str, payload: Optional[dict] = None, params: Optional[dict] = None):
    """Returns ``(status_code, parsed_json_or_None)``; status 0 means unreachable."""
    headers = {"Authorization": f"Bearer {_token}"} if _token else {}
    if web.IS_WEB:
        return web.http(method, _url(path), payload, params, headers)
    try:
        r = requests.request(method, _url(path), json=payload, params=params, headers=headers, timeout=TIMEOUT)  # blocks; slow first-launch callers wrap it in game.loading.run()
    except requests.RequestException:
        return 0, None
    try:
        data = r.json()
    except ValueError:
        data = None
    return r.status_code, data


async def request_async(method: str, path: str, payload: Optional[dict] = None,
                        params: Optional[dict] = None) -> tuple[int, Any]:
    """Browser only: :func:`_request` without freezing the page."""
    headers = {"ngrok-skip-browser-warning": "1"}
    if _token:
        headers["Authorization"] = f"Bearer {_token}"
    return await web.http_async(method, _url(path), payload, params, headers)


def _ok(method: str, path: str, payload: Optional[dict] = None) -> bool:
    return _request(method, path, payload)[0] == 200


def _list_result(status: int, data: Any) -> list[dict]:
    return data if status == 200 and isinstance(data, list) else []


def _list(path: str) -> list[dict]:
    return _list_result(*_request("GET", path))


async def _list_async(path: str) -> list[dict]:
    """Browser only: :func:`_list` without freezing the page."""
    return _list_result(*await request_async("GET", path))


# ---------------------------------------------------------------------------
# Accounts
# ---------------------------------------------------------------------------
def _auth(path: str, username: str, password: str, failure: dict) -> str:
    status, data = _request("POST", path, {"username": username, "password": password})
    if status == 200 and isinstance(data, dict) and data.get("token"):
        set_session(data.get("username", username), data["token"])
        return AUTH_OK
    return failure.get(status, AUTH_ERROR)


def login(username: str, password: str) -> str:
    return _auth("/auth/login", username, password,
                 {404: AUTH_UNKNOWN, 401: AUTH_BAD_PASSWORD, 429: AUTH_RATE_LIMITED, 400: AUTH_INVALID})


def register(username: str, password: str) -> str:
    return _auth("/auth/register", username, password,
                 {409: AUTH_EXISTS, 429: AUTH_RATE_LIMITED, 400: AUTH_INVALID})


# ---------------------------------------------------------------------------
# Chat / notifications / friends (all use the signed-in account)
# ---------------------------------------------------------------------------
def send_chat(recipient: str, message: str) -> bool:
    return _ok("POST", "/chat/send", {"recipient": recipient, "message": message})


def list_chat() -> list[dict]:
    return _list("/chat")


async def list_chat_async() -> list[dict]:
    return await _list_async("/chat")


def list_notifications() -> list[dict]:
    return _list("/notifications")


def mark_notifications_read(notification_id: Optional[int] = None) -> bool:
    return _ok("POST", "/notifications/read", {"notification_id": notification_id})


def send_friend_request(target: str, message: Optional[str] = None) -> bool:
    return _ok("POST", "/friends/request", {"target": target, "message": message or ""})


def accept_friend(requester: str) -> bool:
    return _ok("POST", "/friends/accept", {"requester": requester})


def reject_friend_request(requester: str) -> bool:
    return _ok("POST", "/friends/reject", {"requester": requester})


def remove_friend(friend: str) -> bool:
    return _ok("POST", "/friends/remove", {"friend": friend})


def list_friends() -> list[str]:
    return [d.get("friend") for d in _list("/friends")]


def list_pending_requests() -> list[dict]:
    return _list("/friends/requests")


def list_friend_hosts() -> list[dict]:
    return _list("/hosts/friends")


# ---------------------------------------------------------------------------
# Online players and game invites
# ---------------------------------------------------------------------------
def lobby_state() -> Optional[dict]:
    """Who is online plus pending friend requests and game invites (also the "I am online" heartbeat).

    ``{"players": [...], "requests": [...], "invites": [...]}``, or ``None`` when the server can't be reached.
    """
    return _lobby_result(*_request("GET", "/lobby/state"))


async def lobby_state_async() -> Optional[dict]:
    """Browser only: :func:`lobby_state` without freezing the page (the poll runs every few seconds)."""
    return _lobby_result(*await request_async("GET", "/lobby/state"))


def _lobby_result(status: int, data: Any) -> Optional[dict]:
    if status == 200 and isinstance(data, dict):
        return {key: data.get(key) if isinstance(data.get(key), list) else [] for key in ("players", "requests", "invites")}
    return None


def skin_hash(png: bytes) -> str:
    """The short id the server gives a potato skin (so we only upload and fetch what changed)."""
    return hashlib.sha1(base64.b64encode(png)).hexdigest()[:10]


def upload_skin(png: bytes) -> bool:
    """Show our potato to the other online players."""
    return _ok("PUT", "/me/skin", {"data": base64.b64encode(png).decode("ascii")})


async def upload_skin_async(png: bytes) -> bool:
    """Browser only: :func:`upload_skin` without freezing the page."""
    status, _ = await request_async("PUT", "/me/skin", {"data": base64.b64encode(png).decode("ascii")})
    return status == 200


def player_skin(name: str) -> Optional[tuple[str, bytes]]:
    """``(hash, PNG bytes)`` of an online player's potato, or ``None``."""
    return _skin_result(*_request("GET", f"/players/{urllib.parse.quote(name, safe='')}/skin"))


async def player_skin_async(name: str) -> Optional[tuple[str, bytes]]:
    """Browser only: :func:`player_skin` without freezing the page."""
    return _skin_result(*await request_async("GET", f"/players/{urllib.parse.quote(name, safe='')}/skin"))


def _skin_result(status: int, data: Any) -> Optional[tuple[str, bytes]]:
    if status == 200 and isinstance(data, dict) and isinstance(data.get("data"), str):
        try:
            return str(data.get("skin", "")), base64.b64decode(data["data"], validate=True)
        except (ValueError, binascii.Error):
            return None
    return None


def send_game_invite(target: str) -> bool:
    """Invite a friend to the lobby we are hosting."""
    return _ok("POST", "/invites", {"target": target})


def respond_game_invite(invite_id: int, accept: bool) -> Optional[str]:
    """Answer an invite; returns the lobby's session id when accepted and still open, else ``None``."""
    status, data = _request("POST", "/invites/respond", {"id": invite_id, "accept": accept})
    if status == 200 and accept and isinstance(data, dict):
        return data.get("session_id")
    return None


# ---------------------------------------------------------------------------
# Multiplayer sessions
# ---------------------------------------------------------------------------
def create_multiplayer_session(owner: str, host_name: str, description: str = "Skakavi Krompir host",
                               public: bool = True) -> Optional[dict]:
    """Create a lobby (``public`` ones are listed under open lobbies); returns ``{"session_id", "admin_key"}`` or ``None``."""
    status, data = _request("POST", "/multiplayer/sessions",
                            {"owner": owner, "host_name": host_name, "description": description, "public": public})
    return data if status == 200 and isinstance(data, dict) else None


def end_multiplayer_session(session_id: str, admin_key: str) -> bool:
    return _ok("POST", "/multiplayer/sessions/end", {"session_id": session_id, "admin_key": admin_key})


def list_open_lobbies() -> list[dict]:
    """Public lobbies anybody can join (no account needed), fullest first."""
    return _list("/lobbies/open")


_web_url: Optional[str] = None


def web_url() -> str:
    """Where the browser version lives (empty when the server doesn't say); in the browser that is simply this page."""
    global _web_url
    if web.IS_WEB and not web.is_app():
        return web.origin().rstrip("/")
    if _web_url is None:
        status, data = _request("GET", "/health")
        if status != 200 or not isinstance(data, dict):
            return ""  # unreachable: ask again next time
        _web_url = str(data.get("web_url") or "").rstrip("/")
    return _web_url


JOIN_KEY = "join="


def invite_link(session_id: str) -> str:
    """A link that opens the browser version and joins the lobby; empty if there is no browser version to point to."""
    base = web_url()
    return f"{base}/#{JOIN_KEY}{session_id}" if base else ""


def parse_join_code(text: str) -> str:
    """The lobby id in what somebody pasted: a plain code, or an invite link (``...#join=<id>``)."""
    text = (text or "").strip()
    if JOIN_KEY in text:
        text = text.split(JOIN_KEY, 1)[1]
    return re.split(r"[\s&#?/]", text, maxsplit=1)[0]


def multiplayer_websocket_url(session_id: str, spectate: bool = False) -> str:
    base_url = DIRECTORY_URL.rstrip("/")
    if base_url.startswith("https://"):
        base_url = "wss://" + base_url[len("https://"):]
    elif base_url.startswith("http://"):
        base_url = "ws://" + base_url[len("http://"):]
    return f"{base_url}/multiplayer/ws/{session_id}" + ("?spectate=1" if spectate else "")
