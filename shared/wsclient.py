"""A small WebSocket client (RFC 6455) using only the standard library.

The game used the ``websocket-client`` package, whose import name (``websocket``) collides with an unrelated
PyPI package of the same name; when both are installed Python can import the wrong one and multiplayer fails
with ``module 'websocket' has no attribute 'create_connection'``. This module has no third-party dependency, so
that whole class of problem (and bundling it into the compiled build) disappears.

Only what the game needs is implemented: text messages, ping/pong, close, ``ws://`` and ``wss://``.
"""

from __future__ import annotations

import base64
import hashlib
import os
import socket
import ssl
import struct
import threading
from typing import Optional
from urllib.parse import urlparse

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OP_CONT, OP_TEXT, OP_BINARY, OP_CLOSE, OP_PING, OP_PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA
MAX_MESSAGE = 1 << 20  # refuse anything above 1 MiB


class WebSocketError(Exception):
    """The connection could not be established or broke."""


def accept_key(key: str) -> str:
    """The ``Sec-WebSocket-Accept`` value a server must answer for ``key``."""
    return base64.b64encode(hashlib.sha1((key + GUID).encode()).digest()).decode()


def encode_frame(opcode: int, payload: bytes, mask: bool = True, fin: bool = True) -> bytes:
    """Build one frame. Clients must mask (``mask=True``); servers must not."""
    header = bytearray([(0x80 if fin else 0) | opcode])
    length = len(payload)
    flag = 0x80 if mask else 0
    if length < 126:
        header.append(flag | length)
    elif length < 1 << 16:
        header += bytes([flag | 126]) + struct.pack("!H", length)
    else:
        header += bytes([flag | 127]) + struct.pack("!Q", length)
    if not mask:
        return bytes(header) + payload
    key = os.urandom(4)
    masked = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
    return bytes(header) + key + masked


class WebSocket:
    """A connected socket after a successful handshake."""

    def __init__(self, sock: socket.socket, leftover: bytes = b""):
        self.sock = sock
        self._buf = bytearray(leftover)
        self._send_lock = threading.Lock()
        self.connected = True

    # ----- sending -----
    def send(self, text: str) -> None:
        self._send(OP_TEXT, text.encode("utf-8"))

    def _send(self, opcode: int, payload: bytes) -> None:
        if not self.connected:
            raise WebSocketError("connection closed")
        frame = encode_frame(opcode, payload)
        try:
            with self._send_lock:
                self.sock.sendall(frame)
        except OSError as exc:
            self.connected = False
            raise WebSocketError(str(exc)) from exc

    # ----- receiving -----
    def _read(self, count: int) -> bytes:
        while len(self._buf) < count:
            try:
                chunk = self.sock.recv(65536)
            except OSError as exc:
                self.connected = False
                raise WebSocketError(str(exc)) from exc
            if not chunk:
                self.connected = False
                raise WebSocketError("connection closed by peer")
            self._buf += chunk
        data = bytes(self._buf[:count])
        del self._buf[:count]
        return data

    def _read_frame(self) -> tuple[bool, int, bytes]:
        b0, b1 = self._read(2)
        fin, opcode = bool(b0 & 0x80), b0 & 0x0F
        length = b1 & 0x7F
        if length == 126:
            (length,) = struct.unpack("!H", self._read(2))
        elif length == 127:
            (length,) = struct.unpack("!Q", self._read(8))
        if length > MAX_MESSAGE:
            raise WebSocketError("message too large")
        key = self._read(4) if b1 & 0x80 else None  # servers do not mask, but accept it if they do
        payload = self._read(length)
        if key:
            payload = bytes(b ^ key[i % 4] for i, b in enumerate(payload))
        return fin, opcode, payload

    def recv(self) -> Optional[str]:
        """Block until a text message arrives. Returns ``None`` when the connection was closed."""
        message = bytearray()
        try:
            while True:
                fin, opcode, payload = self._read_frame()
                if opcode == OP_PING:
                    self._send(OP_PONG, payload)
                elif opcode == OP_PONG:
                    continue
                elif opcode == OP_CLOSE:
                    try:
                        self._send(OP_CLOSE, payload[:2])
                    except WebSocketError:
                        pass
                    self.connected = False
                    return None
                elif opcode in (OP_TEXT, OP_BINARY, OP_CONT):
                    message += payload
                    if len(message) > MAX_MESSAGE:
                        raise WebSocketError("message too large")
                    if fin:
                        return message.decode("utf-8", errors="replace")
        except WebSocketError:
            if self.connected:
                self.connected = False
            raise

    def settimeout(self, seconds: Optional[float]) -> None:
        self.sock.settimeout(seconds)

    def close(self) -> None:
        if self.connected:
            self.connected = False
            try:
                self.sock.sendall(encode_frame(OP_CLOSE, struct.pack("!H", 1000)))
            except OSError:
                pass
        try:
            self.sock.close()
        except OSError:
            pass


def create_connection(url: str, timeout: float = 5, ssl_context: Optional[ssl.SSLContext] = None) -> WebSocket:
    """Connect to ``ws://`` / ``wss://`` ``url`` and complete the opening handshake."""
    parsed = urlparse(url)
    if parsed.scheme not in ("ws", "wss") or not parsed.hostname:
        raise WebSocketError(f"not a websocket url: {url}")
    secure = parsed.scheme == "wss"
    port = parsed.port or (443 if secure else 80)
    path = (parsed.path or "/") + (f"?{parsed.query}" if parsed.query else "")
    try:
        sock: socket.socket = socket.create_connection((parsed.hostname, port), timeout=timeout)
        if secure:
            context = ssl_context
            if context is None:
                context = ssl.create_default_context()
                context.minimum_version = ssl.TLSVersion.TLSv1_2
            sock = context.wrap_socket(sock, server_hostname=parsed.hostname)
    except (OSError, ssl.SSLError) as exc:
        raise WebSocketError(f"cannot connect to {parsed.hostname}:{port}: {exc}") from exc

    key = base64.b64encode(os.urandom(16)).decode()
    default_port = 443 if secure else 80
    host_header = parsed.hostname if port == default_port else f"{parsed.hostname}:{port}"
    request = (
        f"GET {path} HTTP/1.1\r\nHost: {host_header}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
        "User-Agent: SkakaviKrompir\r\n"
        f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n"
    )
    try:
        sock.sendall(request.encode())
        response = bytearray()
        while b"\r\n\r\n" not in response:
            chunk = sock.recv(4096)
            if not chunk:
                raise WebSocketError("server closed the connection during the handshake")
            response += chunk
            if len(response) > 65536:
                raise WebSocketError("handshake response too large")
    except OSError as exc:
        sock.close()
        raise WebSocketError(f"handshake failed: {exc}") from exc
    head, _, leftover = bytes(response).partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    status = lines[0].split(" ", 2)
    headers = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:])}
    if len(status) < 2 or status[1] != "101":
        sock.close()
        raise WebSocketError(f"server refused the upgrade: {lines[0]}")
    if headers.get("sec-websocket-accept") != accept_key(key):
        sock.close()
        raise WebSocketError("bad Sec-WebSocket-Accept from server")
    sock.settimeout(None)
    return WebSocket(sock, leftover)
