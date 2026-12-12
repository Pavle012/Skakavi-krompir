"""Browser (Pygbag / WebAssembly) support. Everything here is a no-op or unused on desktop.

Only modules listed in the browser's standard library are used; the rest goes through a small piece of
JavaScript installed by :func:`setup`.
"""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import os
import sys
import threading
from collections.abc import Callable
from typing import Any, Optional

IS_WEB = sys.platform == "emscripten"
DATA_DIR = "/tmp/skakavi"  # in-memory: gone on reload (see game.cloud)
_tasks: set = set()             # keeps background tasks alive

_JS = r"""
(function () {
  if (window.sk) return;
  const sockets = {}; let nextId = 1;
  const sk = window.sk = { dialog: null };

  sk.http = function (method, url, headers, body) {
    try {
      const x = new XMLHttpRequest();
      x.open(method, url, false);
      const h = JSON.parse(headers);
      for (const k in h) x.setRequestHeader(k, h[k]);
      x.send(body || null);
      return JSON.stringify({status: x.status, body: x.responseText});
    } catch (e) { return JSON.stringify({status: 0, body: ""}); }
  };

  sk.wsOpen = function (url) {
    const id = nextId++;
    const s = sockets[id] = {queue: [], inbox: [], closed: false};
    try {
      s.ws = new WebSocket(url);
      s.ws.onopen = () => { s.queue.forEach(m => s.ws.send(m)); s.queue = []; };
      s.ws.onmessage = e => s.inbox.push(e.data);
      s.ws.onclose = s.ws.onerror = () => { s.closed = true; };
    } catch (e) { s.closed = true; }
    return id;
  };
  sk.wsSend = function (id, text) {
    const s = sockets[id];
    if (!s || s.closed) return false;
    if (s.ws.readyState === 1) s.ws.send(text); else s.queue.push(text);
    return true;
  };
  sk.wsPoll = function (id) {
    const s = sockets[id];
    if (!s) return JSON.stringify({m: [], closed: true});
    return JSON.stringify({m: s.inbox.splice(0), closed: s.closed});
  };
  sk.wsClose = function (id) {
    const s = sockets[id];
    if (s && s.ws) try { s.ws.close(1000); } catch (e) {}
    delete sockets[id];
  };

  const replies = {};
  sk.fetch = function (method, url, headers, body) {
    const id = nextId++;
    fetch(url, {method: method, headers: JSON.parse(headers), body: body || undefined})
      .then(async r => { replies[id] = {status: r.status, body: await r.text()}; })
      .catch(() => { replies[id] = {status: 0, body: ""}; });
    return id;
  };
  sk.reply = id => { const r = replies[id]; if (!r) return ""; delete replies[id]; return JSON.stringify(r); };

  function overlay(title, input, onOk, okLabel, cancelLabel) {
    const wrap = document.createElement("div");
    wrap.id = "sk-dialog";
    wrap.style.cssText = "position:fixed;inset:0;z-index:1000;background:#000b;display:flex;" +
      "align-items:flex-start;justify-content:center;padding:12vh 16px 0;font-family:sans-serif";
    const box = document.createElement("div");
    box.style.cssText = "background:#1e1e2d;color:#fff;border:2px solid #6464a0;border-radius:14px;" +
      "padding:16px;width:100%;max-width:420px";
    const h = document.createElement("div");
    h.textContent = title; h.style.marginBottom = "10px";
    input.style.cssText = "box-sizing:border-box;width:100%;font-size:18px;padding:8px;margin-bottom:12px";
    const row = document.createElement("div");
    row.style.cssText = "display:flex;gap:10px";
    function button(label, color, fn) {
      const b = document.createElement("button");
      b.textContent = label; b.onclick = fn;
      b.style.cssText = "flex:1;font-size:18px;padding:10px;border:0;border-radius:8px;color:#fff;background:" + color;
      row.appendChild(b);
    }
    function done(value) {
      wrap.remove(); sk.dialog = {value: value};
      const c = document.getElementById("canvas"); if (c) c.focus();
    }
    if (okLabel) button(okLabel, "#248c46", () => done(onOk()));
    button(cancelLabel, "#a02828", () => done(null));
    // SDL listens on window: stop the events here or it swallows the typing
    ["keydown", "keyup", "keypress"].forEach(n => wrap.addEventListener(n, e => {
      e.stopPropagation();
      if (n === "keydown" && e.key === "Enter" && okLabel) done(onOk());
      if (n === "keydown" && e.key === "Escape") done(null);
    }));
    box.append(h, input, row); wrap.appendChild(box); document.body.appendChild(wrap);
    input.focus();
  }

  sk.prompt = function (title, value, password, maxLen, ok, cancel) {
    sk.dialog = null;
    const i = document.createElement("input");
    i.type = password ? "password" : "text";
    i.value = value; i.maxLength = maxLen; i.autocapitalize = "off";
    overlay(title, i, () => i.value, ok, cancel);
  };
  sk.pickFile = function (title, accept, cancel) {
    sk.dialog = null;
    const i = document.createElement("input");
    i.type = "file"; i.accept = accept;
    overlay(title, i, null, null, cancel);
    i.onchange = () => {
      const f = i.files[0]; if (!f || f.size > 2000000) return;
      const r = new FileReader();
      r.onload = () => {
        document.getElementById("sk-dialog").remove();
        sk.dialog = {value: JSON.stringify({name: f.name, data: r.result.split(",")[1] || ""})};
      };
      r.readAsDataURL(f);
    };
  };
  sk.dialogResult = () => sk.dialog === null ? "" : JSON.stringify(sk.dialog);

  // the remembered login is the only thing the game keeps in the browser
  sk.get = k => { try { return localStorage.getItem(k) || ""; } catch (e) { return ""; } };
  sk.set = (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} };
  sk.remove = k => { try { localStorage.removeItem(k); } catch (e) {} };
  sk.copy = text => { if (navigator.clipboard) navigator.clipboard.writeText(text).catch(() => {}); };
  sk.size = () => window.innerWidth + "x" + window.innerHeight;
})();
"""


def _window() -> Any:
    import platform

    return platform.window  # type: ignore[attr-defined]


def js() -> Any:
    """The ``window.sk`` helper object."""
    return _window().sk


def setup() -> None:
    """Install the JavaScript helpers. Call once, before anything uses them."""
    _window().eval(_JS)


def origin() -> str:
    return str(_window().location.origin)


def window_size() -> tuple[int, int]:
    w, h = str(js().size()).split("x")
    return int(w), int(h)


def copy_text(text: str) -> None:
    js().copy(text)


# ---------------------------------------------------------------------------
# async helpers
# ---------------------------------------------------------------------------
async def call(value: Any) -> Any:
    """``await`` the result of a callback if it returned a coroutine, else return it unchanged."""
    return await value if inspect.isawaitable(value) else value


def spawn(fn: Callable, *args: Any) -> None:
    """Run ``fn`` in the background: a daemon thread on desktop, a task in the browser (where ``fn`` may be async)."""
    if not IS_WEB:
        threading.Thread(target=fn, args=args, daemon=True).start()
        return

    async def run() -> None:
        await asyncio.sleep(0)
        await call(fn(*args))

    task = asyncio.create_task(run())
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


# ---------------------------------------------------------------------------
# HTTP / WebSocket
# ---------------------------------------------------------------------------
def _request_args(method: str, url: str, payload: Optional[dict], params: Optional[dict],
                  headers: Optional[dict]) -> tuple[str, str, str, str]:
    if params:
        from urllib.parse import urlencode

        url += "?" + urlencode({k: v for k, v in params.items() if v is not None})
    headers = dict(headers or {})
    body = ""
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body = json.dumps(payload)
    return method, url, json.dumps(headers), body


def _parse(raw: str) -> tuple[int, Any]:
    reply = json.loads(raw)
    try:
        data = json.loads(reply["body"])
    except ValueError:
        data = None
    return reply["status"], data


def http(method: str, url: str, payload: Optional[dict] = None, params: Optional[dict] = None,
         headers: Optional[dict] = None) -> tuple[int, Any]:
    """Blocking request (like the desktop client). Returns ``(status, json_or_None)``; status 0 = unreachable.
    The whole page freezes meanwhile, so nothing that happens during play may use it."""
    return _parse(str(js().http(*_request_args(method, url, payload, params, headers))))


async def http_async(method: str, url: str, payload: Optional[dict] = None, params: Optional[dict] = None,
                     headers: Optional[dict] = None) -> tuple[int, Any]:
    """:func:`http` that lets the game keep running."""
    request = js().fetch(*_request_args(method, url, payload, params, headers))
    while True:
        raw = str(js().reply(request))
        if raw:
            return _parse(raw)
        await asyncio.sleep(0.05)


class BrowserSocket:
    """The subset of ``wsclient.WebSocket`` the game uses, without blocking: poll :meth:`poll`."""

    def __init__(self, url: str):
        self.id = js().wsOpen(url)

    def send(self, text: str) -> None:
        if not js().wsSend(self.id, text):
            raise OSError("connection closed")

    def poll(self) -> tuple[list[str], bool]:
        reply = json.loads(str(js().wsPoll(self.id)))
        return reply["m"], reply["closed"]

    def close(self) -> None:
        js().wsClose(self.id)


# ---------------------------------------------------------------------------
# Dialogs (needed for phones: the canvas can't open the on-screen keyboard)
# ---------------------------------------------------------------------------
async def _dialog_result() -> Optional[str]:
    import pygame

    while True:
        raw = str(js().dialogResult())
        if raw:
            pygame.event.clear()
            return json.loads(raw)["value"]
        await asyncio.sleep(0.05)


async def prompt(title: str, value: str = "", password: bool = False, max_len: int = 64,
                 ok: str = "OK", cancel: str = "X") -> Optional[str]:
    js().prompt(title, value, password, max_len, ok, cancel)
    return await _dialog_result()


async def pick_file(title: str, extensions: list[str], cancel: str = "X") -> str:
    """Let the player choose a file; returns the path of a temporary copy, or ''."""
    js().pickFile(title, ",".join(extensions), cancel)
    result = await _dialog_result()
    if not result:
        return ""
    chosen = json.loads(result)
    path = os.path.join("/tmp", "upload" + os.path.splitext(chosen["name"])[1].lower())
    with open(path, "wb") as fh:
        fh.write(base64.b64decode(chosen["data"]))
    return path
