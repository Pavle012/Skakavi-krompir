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
  // Screen tints are composited by the browser (the graphics chip) instead of pixel by pixel in Python.
  let tint = null;
  function buildTint(c, colors, steps, step) {
    const root = document.createElement("div");
    root.id = "sk-tint";
    root.style.cssText = "position:fixed;inset:0;pointer-events:none;z-index:10";
    const layer = () => {
      const d = document.createElement("canvas");
      d.style.cssText = "position:absolute;left:0;top:0;width:100%;height:100%;opacity:0";
      root.appendChild(d); return d;
    };
    const edges = colors.map(() => layer());
    const fills = [layer(), layer()];
    fills.forEach(f => { f.width = f.height = 1; f.style.opacity = 1; });
    document.body.appendChild(root);
    tint = {root, edges, fills, colors, steps, step, size: ""};
  }
  sk.tint = function (state) {
    const s = JSON.parse(state), c = document.getElementById("canvas");
    if (!tint) buildTint(c, s.colors, s.steps, s.step);
    if (tint.size !== c.width + "x" + c.height) {  // paint the edge gradients once per resolution
      tint.size = c.width + "x" + c.height;
      tint.edges.forEach((d, n) => {
        d.width = c.width; d.height = c.height;
        const g = d.getContext("2d"), rgb = tint.colors[n].join(","), w = tint.step;
        for (let i = 0; i < tint.steps; i++) {
          const alpha = Math.floor(125 * Math.pow(1 - i / tint.steps, 2.2)) / 255, at = i * w + w / 2;
          g.strokeStyle = "rgba(" + rgb + "," + alpha + ")"; g.lineWidth = w;
          g.strokeRect(at, at, c.width - 2 * at, c.height - 2 * at);
        }
      });
    }
    tint.edges.forEach((d, n) => { d.style.opacity = s.levels[n]; });
    tint.fills.forEach((f, n) => {
      const v = s.fills[n];
      f.style.background = v ? "rgba(" + v.join(",") + ")" : "transparent";
    });
  };
  sk.noTint = () => { if (tint) { tint.edges.forEach(d => d.style.opacity = 0);
    tint.fills.forEach(f => f.style.background = "transparent"); } };

  sk.release = function (text) {
    const t = JSON.parse(text); sk.dialog = null;
    const make = (tag, css, content) => {
      const e = document.createElement(tag); e.style.cssText = css; if (content) e.textContent = content; return e; };
    const wrap = make("div", "position:fixed;inset:0;z-index:1000;background:#000c;display:flex;overflow:auto;" +
      "padding:16px;font-family:sans-serif;touch-action:pan-y");
    wrap.id = "sk-dialog";
    const box = make("div", "margin:auto;background:#1e1e2d;color:#fff;border:2px solid #6464a0;" +
      "border-radius:14px;padding:16px;width:100%;max-width:460px");
    const title = make("h3", "margin:0 0 10px", t.title);
    const list = make("div", "", t.loading);
    const all = make("a", "display:block;color:#9cf;margin:12px 0", t.all);
    all.href = "https://github.com/Pavle012/Skakavi-krompir/releases/latest"; all.target = "_blank"; all.rel = "noopener";
    const close = make("button", "width:100%;font-size:18px;padding:10px;border:0;border-radius:8px;color:#fff;" +
      "background:#a02828", t.close);
    close.onclick = () => { wrap.remove(); sk.dialog = {value: ""}; };
    box.append(title, list, all, close); wrap.appendChild(box); document.body.appendChild(wrap);

    const ua = navigator.userAgent;
    const os = /Android|iPhone|iPad/.test(ua) ? "" : /Windows/.test(ua) ? "windows" : /Linux/.test(ua) ? "linux" : "";
    const arm = /aarch64|arm64/i.test(ua);
    const fits = n => os === "windows" ? /\.exe$|windows/i.test(n)
      : os === "linux" && /linux|\.deb$/i.test(n) && /arm64|aarch64/i.test(n) === arm;
    fetch("/release").then(r => { if (!r.ok) throw 0; return r.json(); }).then(release => {
      list.textContent = ""; title.textContent = t.title + " \u00b7 " + release.tag;
      release.assets.sort((a, b) => fits(b.name) - fits(a.name)).forEach(a => {
        const link = make("a", "display:block;padding:10px;margin:6px 0;border-radius:8px;text-decoration:none;" +
          "color:#fff;overflow-wrap:anywhere;background:" + (fits(a.name) ? "#248c46" : "#3a3a55"));
        link.href = a.url; link.textContent = a.name + " (" + (a.size / 1048576).toFixed(0) + " MB)";
        if (fits(a.name)) link.appendChild(make("small", "display:block;opacity:.85", t.recommended));
        list.appendChild(link);
      });
    }).catch(() => { list.textContent = t.failed; });
  };

  sk.dialogResult = () => sk.dialog === null ? "" : JSON.stringify(sk.dialog);

  // the remembered login is the only thing the game keeps in the browser
  sk.get = k => { try { return localStorage.getItem(k) || ""; } catch (e) { return ""; } };
  sk.set = (k, v) => { try { localStorage.setItem(k, v); } catch (e) {} };
  sk.remove = k => { try { localStorage.removeItem(k); } catch (e) {} };
  sk.copy = text => { if (navigator.clipboard) navigator.clipboard.writeText(text).catch(() => {}); };
  sk.size = () => window.innerWidth + "x" + window.innerHeight;
  sk.ratio = () => window.devicePixelRatio || 1;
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


def is_app() -> bool:
    """True inside the Android app (see ``android/``), which provides ``window.SkakaviNative``."""
    # ask in JavaScript: bool() of a JavaScript object raises in Pygbag
    return IS_WEB and str(_window().eval("window.SkakaviNative ? 'app' : ''")) == "app"


def api_base() -> str:
    """Where the online service is: the app is told, a web page is served by it."""
    if is_app():
        return str(_window().eval("window.SKAKAVI_API"))
    return origin()


def app_load(key: str) -> str:
    return str(_window().SkakaviNative.load(key))


def app_save(key: str, data: str) -> None:
    _window().SkakaviNative.save(key, data)


def app_minimize() -> None:
    _window().SkakaviNative.minimize()


def location_hash() -> str:
    """The part of the page address after ``#`` (an invite link carries ``join=<lobby id>`` there)."""
    try:
        return str(_window().location.hash).lstrip("#")
    except (AttributeError, TypeError):
        return ""


def clear_location_hash() -> None:
    """Drop the ``#...`` from the address so a reload does not join the same lobby again."""
    try:
        _window().history.replaceState(None, "", _window().location.pathname + _window().location.search)
    except (AttributeError, TypeError):
        pass


def window_size() -> tuple[int, int]:
    w, h = str(js().size()).split("x")
    return int(w), int(h)


def pixel_ratio() -> float:
    """Device pixels per CSS pixel (2 on most phones and HiDPI screens)."""
    try:
        return float(js().ratio())
    except (TypeError, ValueError, AttributeError):
        return 1.0


_tint = ""          # what the browser currently shows
_tint_used = False  # whether this frame asked for a tint


def set_tint(colors: list, steps: int, step: int, levels: list[float], fills: list) -> None:
    """Edge gradients (one per colour, ``levels`` 0..1) and up to two ``[r, g, b, alpha 0..1]`` washes."""
    global _tint, _tint_used
    _tint_used = True
    state = json.dumps({"colors": colors, "steps": steps, "step": step, "levels": levels, "fills": fills})
    if state != _tint:
        _tint = state
        js().tint(state)


def end_frame() -> None:
    """Remove the tint as soon as a frame is drawn without one (menus, game over)."""
    global _tint, _tint_used
    if not _tint_used and _tint:
        _tint = ""
        js().noTint()
    _tint_used = False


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
    if is_app():
        headers["ngrok-skip-browser-warning"] = "1"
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


async def show_release(text: dict) -> None:
    """The download list of the latest desktop release; returns when closed."""
    js().release(json.dumps(text))
    await _dialog_result()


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
