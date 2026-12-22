"""Live solo games: the player streams seed + inputs and watchers re-simulate the run.

The simulations are deterministic, so this is all a watcher needs to see exactly what the player sees.
Nothing here ever blocks the game loop: on desktop the sockets live in threads, in the browser they are polled.
"""

from __future__ import annotations

import json
import queue
import threading
import time
from typing import Any, Optional

from shared import friends_client, web

if not web.IS_WEB:  # needs raw sockets and ssl
    from shared import wsclient

FLUSH_SECONDS = 0.2


def url(path: str) -> str:
    base = friends_client.DIRECTORY_URL.rstrip("/")
    return base.replace("https://", "wss://", 1).replace("http://", "ws://", 1) + path


class _Link:
    """One websocket: ``send`` queues, ``poll`` returns what has arrived. ``closed`` once it is over."""

    def __init__(self, address: str):
        self.closed = False
        self._stop = False
        self._inbox: queue.Queue[str] = queue.Queue()
        self._outbox: queue.Queue[Optional[str]] = queue.Queue()
        self._web: Any = None
        if web.IS_WEB:
            self._web = web.BrowserSocket(address)
        else:
            threading.Thread(target=self._run, args=(address,), daemon=True).start()

    def _run(self, address: str) -> None:
        sock = None
        try:
            sock = wsclient.create_connection(address, timeout=5)
            sock.settimeout(None)
            threading.Thread(target=self._write, args=(sock,), daemon=True).start()
            while not self._stop:
                data = sock.recv()
                if data is None:
                    break
                self._inbox.put(data)
        except Exception as exc:
            print(f"[Live] {exc}")
        self.closed = True
        self._outbox.put(None)

    def _write(self, sock: Any) -> None:
        try:
            while (text := self._outbox.get()) is not None:
                sock.send(text)
        except Exception as exc:
            print(f"[Live] {exc}")
        sock.close()

    def send(self, message: dict) -> None:
        text = json.dumps(message)
        if self._web is None:
            self._outbox.put(text)
            return
        try:
            self._web.send(text)
        except OSError:
            self.closed = True

    def poll(self) -> list[dict]:
        if self._web is not None:
            texts, closed = self._web.poll()
            self.closed = self.closed or closed
        else:
            texts = []
            while not self._inbox.empty():
                texts.append(self._inbox.get())
        return [json.loads(x) for x in texts]

    def close(self) -> None:
        self._stop = True
        if self._web is not None:
            self._web.close()
        else:
            self._outbox.put(None)   # flushes what is queued, then closes the socket


class Publisher:
    """The playing side. Kept open over restarts, so watchers stay for the next run."""

    def __init__(self, token: str, link: Any = None, clock=time.monotonic):
        self._link = link or _Link(url("/live/publish"))
        self._link.send({"token": token})
        self._clock = clock
        self._jumps: list[int] = []
        self._moves: list[list[int]] = []
        self._steps = self._sent = self._move = 0
        self._last = clock()

    @property
    def closed(self) -> bool:
        return self._link.closed

    def start(self, run: dict) -> None:
        self._jumps, self._moves = [], []
        self._steps = self._sent = self._move = 0
        self._link.send({"type": "start", "run": run})

    def step(self, index: int, jump: bool, move: int = 0) -> None:
        """Record step number ``index`` (from 0) with the inputs it was simulated with."""
        if jump:
            self._jumps.append(index)
        if move != self._move:
            self._move = move
            self._moves.append([index, move])
        self._steps = index + 1

    def flush(self, force: bool = False) -> None:
        if self._steps == self._sent or (not force and self._clock() - self._last < FLUSH_SECONDS):
            return
        self._link.send({"type": "ticks", "steps": self._steps, "jumps": self._jumps, "moves": self._moves})
        self._jumps, self._moves = [], []
        self._sent, self._last = self._steps, self._clock()

    def end(self) -> None:
        self.flush(force=True)
        self._link.send({"type": "end"})

    def close(self) -> None:
        self._link.close()


class Viewer:
    """The watching side: collects what the player has done so far."""

    def __init__(self, name: str, token: str, link: Any = None):
        self.name = name
        self._link = link or _Link(url("/live/watch"))
        self._link.send({"token": token, "name": name})
        self.run: Optional[dict] = None
        self.number = 0          # goes up with every new run
        self.gone = False        # the player left (or we lost the connection)
        self._reset()

    def _reset(self) -> None:
        self.jumps: set[int] = set()
        self._moves: dict[int, int] = {}
        self.steps = 0
        self.ended = False

    def move_at(self, index: int, current: int) -> int:
        return self._moves.get(index, current)

    def poll(self) -> None:
        for msg in self._link.poll():
            kind = msg.get("type")
            if kind == "start":
                self._reset()
                self.run = msg["run"]
                self.number += 1
            elif kind == "ticks":
                self.jumps.update(msg["jumps"])
                self._moves.update((i, m) for i, m in msg["moves"])
                self.steps = msg["steps"]
            elif kind == "end":
                self.ended = True
            elif kind == "gone":
                self.gone = True
        if self._link.closed:
            self.gone = True

    def close(self) -> None:
        self._link.close()


class Pacer:
    """How many steps to simulate this frame: real time, a little behind the player, catching up when far behind."""

    LAG = 30        # about half a second, so network jitter does not show as stutter
    MAX_LAG = 90

    def __init__(self) -> None:
        self.acc = 0.0

    def take(self, done: int, available: int, dt: float, ended: bool = False) -> int:
        behind = available - done
        if behind <= 0:
            self.acc = 0.0
            return 0
        if behind > self.MAX_LAG and not ended:
            self.acc = 0.0
            return behind - self.LAG
        self.acc += dt * 60
        n = min(int(self.acc), behind)
        self.acc -= n
        return n
