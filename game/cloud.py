"""Cloud save: the signed-in player's data lives on the server, the device only remembers the login.

While the game runs, its files sit in a temporary *workspace* (which the rest of the game treats as the
data directory). Signing in downloads the account's files into it; changes are uploaded every few seconds
and on exit. Guests get the same workspace, which is thrown away when the game closes.

The Android app must work offline, so there the workspace is also kept on the phone (one save per account,
one for guests). ``synced`` remembers what each file looked like when it last matched the server: a file
that has changed since then wins over the server's copy at the next sign-in, and is uploaded.
"""

from __future__ import annotations

import atexit
import base64
import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
from typing import Optional

from game import records, settings
from shared import dependencies, friends_client, web

SCORES = "scores.json"  # virtual file: the rows of scores.db, merged by the server
_PLAIN = ("settings.json", "achievements.json", "stats.json", "potato.png", "font.ttf")
_FOLDERS = ("replays", "sounds")
_MARKER = "cloud_imported"  # in the device folder: old local data has been uploaded once
MAX_BATCH = 4_000_000  # base64 characters per upload request
INTERVAL = 3.0

_workspace = ""
_device = ""
_user: Optional[str] = None  # set only after a successful download: nothing is uploaded before that
_sent: dict[str, object] = {}  # path -> stamp of what the server has
_lock = threading.Lock()
_next = 0.0
GUEST = "guest"
_slot = GUEST  # Android app: whose save is in the workspace
_synced: dict[str, str] = {}  # Android app: path -> hash of the content the server has
_saved: object = None


def start() -> None:
    """Switch the game to a fresh temporary data folder. Call once, before anything reads data."""
    global _workspace, _device, _user
    _device = dependencies.get_user_data_dir()
    _workspace = web.DATA_DIR if web.IS_WEB else tempfile.mkdtemp(prefix="skakavi-")
    os.makedirs(_workspace, exist_ok=True)
    dependencies.set_device_dir(_device)
    dependencies.set_custom_data_dir(_workspace)
    _user = None
    _sent.clear()
    if not web.IS_WEB:
        atexit.register(_cleanup)
    if web.is_app():
        _load_device(friends_client.remembered_login().get("username") or GUEST)


def _cleanup() -> None:
    push(wait=True)
    shutil.rmtree(_workspace, ignore_errors=True)


def active_user() -> Optional[str]:
    return _user


def _stamp(path: str) -> tuple[int, int]:
    stat = os.stat(path)
    return stat.st_mtime_ns, stat.st_size


def _local_files(root: str) -> dict[str, str]:
    """Syncable files below ``root`` as ``{cloud path: file path}``."""
    found = {name: os.path.join(root, name) for name in _PLAIN}
    for folder in _FOLDERS:
        directory = os.path.join(root, folder)
        if os.path.isdir(directory):
            found.update({f"{folder}/{n}": os.path.join(directory, n) for n in os.listdir(directory)})
    found[SCORES] = os.path.join(root, "scores.db")
    return {name: path for name, path in found.items() if os.path.isfile(path) and not _is_bundled(name, path)}


def _is_bundled(name: str, path: str) -> bool:
    """The default potato/font are copied into the data folder; those are not the player's data."""
    if name not in ("potato.png", "font.ttf"):
        return False
    with open(path, "rb") as mine, open(dependencies.resource_path(os.path.join("assets", name)), "rb") as ours:
        return mine.read() == ours.read()


def _read(name: str, path: str) -> bytes:
    if name == SCORES:
        return json.dumps(records.export_rows()).encode()
    with open(path, "rb") as fh:
        return fh.read()


def _write(name: str, data: bytes) -> None:
    if name == SCORES:
        records.import_rows(json.loads(data))
        return
    path = os.path.join(_workspace, *name.split("/"))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)


def pull() -> bool:
    """Download the signed-in account's data. False if the server couldn't be reached."""
    global _user
    name = friends_client.current_user()
    if not name:
        return False
    if _user == name:
        return True
    if web.is_app() and name != _slot:
        _load_device(name)
    status, data = friends_client._request("GET", "/sync")
    if status != 200 or not isinstance(data, dict):
        return False
    remote = data.get("files", {})
    changed, deleted = _offline_changes() if web.is_app() else ({}, [])
    _sent.clear()
    if not remote:
        _import_old_data()
    for path, encoded in remote.items():
        try:
            _write(path, base64.b64decode(encoded))
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"[Cloud] could not load {path}: {exc}")
    for path, content in changed.items():
        _write(path, content)
    for path in deleted:
        if path in remote:
            _sent[path] = (0, 0)  # gone here: the next push deletes it there too
            try:
                os.remove(os.path.join(_workspace, *path.split("/")))
            except OSError:
                pass
    settings.load(force=True)
    local = _local_files(_workspace)
    # What matches the server needs no upload. Merged files and local-only files go up with the next push.
    _sent.update({p: _stamp(f) for p, f in local.items() if p in remote and p != SCORES and p not in changed})
    _user = name
    push(wait=True)
    return True


def _import_old_data() -> None:
    """A new cloud account takes over what earlier versions saved on this device (the originals are kept)."""
    marker = os.path.join(_device, _MARKER)
    if web.IS_WEB or os.path.exists(marker):
        return
    workspace = dependencies.custom_data_dir
    dependencies.set_custom_data_dir(_device)
    try:
        old = {name: _read(name, path) for name, path in _local_files(_device).items()}
    finally:
        dependencies.set_custom_data_dir(workspace)
    if not old:
        return
    for name, data in old.items():
        _write(name, data)
    with open(marker, "w", encoding="utf-8") as fh:
        fh.write(friends_client.current_user() or "")


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _load_device(slot: str) -> None:
    """Android app: put what the phone kept for ``slot`` into the workspace."""
    global _slot, _synced, _saved
    _slot, _synced, _saved = slot, {}, None
    try:
        stored = json.loads(web.app_load(slot) or "{}")
        for name, encoded in stored.get("files", {}).items():
            _write(name, base64.b64decode(encoded))
        _synced = dict(stored.get("synced", {}))
    except (OSError, ValueError, TypeError, AttributeError) as exc:
        print(f"[Cloud] could not load the phone's save: {exc}")


def save_device() -> None:
    """Android app: keep the workspace on the phone, if anything changed since the last time."""
    global _saved
    if not web.is_app():
        return
    try:
        local = _local_files(_workspace)
        stamps = {name: _stamp(path) for name, path in local.items()}
        state = (_slot, stamps, dict(_sent))
        if state == _saved:
            return
        files = {name: _read(name, path) for name, path in local.items()}
        for name, data in files.items():
            if _sent.get(name) == stamps[name]:
                _synced[name] = _hash(data)
        if _user:  # a deletion the server already knows about
            for name in [n for n in _synced if n not in local and n not in _sent]:
                del _synced[name]
        encoded = {name: base64.b64encode(data).decode("ascii") for name, data in files.items()}
        web.app_save(_slot, json.dumps({"files": encoded, "synced": _synced}))
        _saved = state
    except OSError as exc:
        print(f"[Cloud] could not save on the phone: {exc}")


def _offline_changes() -> tuple[dict[str, bytes], list[str]]:
    """Files changed and deleted since they last matched the server (scores are merged, so not listed)."""
    local = _local_files(_workspace)
    changed = {}
    for name, path in local.items():
        if name != SCORES and name in _synced:
            data = _read(name, path)
            if _hash(data) != _synced[name]:
                changed[name] = data
    return changed, [name for name in _synced if name != SCORES and name not in local]


def _collect() -> tuple[dict[str, str], list[str], dict[str, object]]:
    """Changed files (base64), deleted paths, and the stamps to remember if the upload works."""
    local = _local_files(_workspace)
    changed, stamps = {}, {}
    for name, path in local.items():
        stamp = _stamp(path)
        if _sent.get(name) != stamp:
            changed[name] = base64.b64encode(_read(name, path)).decode("ascii")
            stamps[name] = stamp
    return changed, [name for name in _sent if name not in local], stamps


def _upload(changed: dict[str, str], deleted: list[str], stamps: dict[str, object]) -> None:
    """Send in batches; whatever fails is retried by a later push. The caller holds ``_lock``."""
    try:
        batch: dict[str, str] = {}
        size = 0
        names = list(changed)
        for index, name in enumerate(names):
            batch[name] = changed[name]
            size += len(changed[name])
            next_size = len(changed[names[index + 1]]) if index + 1 < len(names) else 0
            if index + 1 == len(names) or size + next_size > MAX_BATCH:
                if not friends_client._ok("PUT", "/sync", {"files": batch, "delete": []}):
                    return
                _sent.update({n: stamps[n] for n in batch})
                batch, size = {}, 0
        if deleted and friends_client._ok("PUT", "/sync", {"files": {}, "delete": deleted}):
            for name in deleted:
                _sent.pop(name, None)
    finally:
        _lock.release()


async def _upload_web(changed: dict[str, str], deleted: list[str], stamps: dict[str, object]) -> None:
    """:func:`_upload` for the browser: one request, without blocking the game."""
    try:
        status, _ = await friends_client.request_async("PUT", "/sync", {"files": changed, "delete": deleted})
        if status == 200:
            _sent.update(stamps)
            for name in deleted:
                _sent.pop(name, None)
    finally:
        _lock.release()


def push(wait: bool = False) -> None:
    """Upload what changed. Files are read now; the network part runs in the background unless ``wait``."""
    if not _user or friends_client.current_user() != _user:
        return
    if not _lock.acquire(blocking=wait and not web.IS_WEB):  # blocking would freeze a browser
        return  # an upload is already running
    try:
        work = _collect()
    except OSError as exc:
        _lock.release()
        print(f"[Cloud] could not read local data: {exc}")
        return
    if not work[0] and not work[1]:
        _lock.release()
    elif web.IS_WEB:
        web.spawn(_upload_web, *work)
    elif wait:
        _upload(*work)
    else:
        web.spawn(_upload, *work)


def tick() -> None:
    """Called once per frame."""
    global _next
    if time.monotonic() >= _next:
        _next = time.monotonic() + INTERVAL
        push()
        save_device()
