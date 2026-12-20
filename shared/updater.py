"""Self-update: find the newest release, download the right build and swap it in for the running one.

The game checks for a newer release at launch (``game/updates.py`` shows the prompts); this module is the
pure part of that and has no pygame in it, so it is easy to test:

* :func:`check_for_update` asks the online service (which caches GitHub's answer) and falls back to GitHub.
  Only the *latest stable* release counts: GitHub's ``releases/latest`` never returns prereleases or
  drafts, so nightly (alpha) builds are left alone.
* :func:`install` downloads the release asset for this platform next to the running executable and
  swaps it in. A Linux install under ``/usr/local/bin`` (the .deb) is not writable by the player, so
  there the swap goes through ``pkexec`` (a normal desktop password prompt).
* :func:`schedule_relaunch` starts the new build once the old process has exited.

Release asset names are part of the contract with ``.github/workflows/buildontag.yml``, see
:func:`platform_asset_name` and ``tests/test_updater_asset_filter.py``.

The network and process modules (``urllib.request``, ``http.client``, ``subprocess``) are imported where they
are used: the browser build imports this module too, and has no use for them.

The old ``updater.sh`` / ``updater.bat`` scripts and :func:`start_update` are deprecated and no longer used
by the game, but they stay in the repository: releases before the in-game updater download and run them
straight from the ``main`` branch.
"""

from __future__ import annotations

import atexit
import json
import os
import platform
import re
import sys
import tempfile
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from typing import Optional

from shared.version import __version__

REPO = "Pavle012/Skakavi-krompir"
GITHUB_RELEASE_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES_PAGE = f"https://github.com/{REPO}/releases/latest"
USER_AGENT = "skakavi-krompir-updater"
CHUNK = 64 * 1024

# ``progress(stage, done, total)``: stage is "download" (bytes done of total, total 0 = unknown) or "install"
Progress = Callable[[str, int, int], None]

# every UpdateError.code, each with an "update.err_<code>" text in game/lang
ERROR_CODES = ("check", "unsupported", "no_asset", "download", "size", "invalid", "not_writable", "denied", "replace")


class UpdateError(Exception):
    """An update step failed; ``code`` is one of :data:`ERROR_CODES`, ``detail`` is for the log."""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


# ---------------------------------------------------------------------------
# Versions and releases
# ---------------------------------------------------------------------------
def parse_version(text: object) -> Optional[tuple[int, ...]]:
    """``"v3.5.0"`` / ``"3.5"`` -> ``(3, 5, 0)`` / ``(3, 5)``; anything else -> ``None``."""
    match = re.match(r"\s*[vV]?(\d+(?:\.\d+)*)", str(text))
    return tuple(int(part) for part in match.group(1).split(".")) if match else None


def is_newer(candidate: object, current: object) -> bool:
    """True when ``candidate`` is a strictly higher version than ``current`` (unparseable never is)."""
    new, old = parse_version(candidate), parse_version(current)
    if new is None or old is None:
        return False
    width = max(len(new), len(old))
    return new + (0,) * (width - len(new)) > old + (0,) * (width - len(old))


@dataclass(frozen=True)
class Asset:
    name: str
    size: int
    url: str


@dataclass(frozen=True)
class Release:
    tag: str
    assets: tuple[Asset, ...]

    @property
    def version(self) -> str:
        parts = parse_version(self.tag)
        return ".".join(str(p) for p in parts) if parts else self.tag

    def asset(self, name: str) -> Optional[Asset]:
        return next((a for a in self.assets if a.name == name), None)


def parse_release(raw: object) -> Optional[Release]:
    """Read a release in either the online service's shape or GitHub's own; ``None`` for anything unusable."""
    if not isinstance(raw, dict) or raw.get("prerelease") or raw.get("draft"):
        return None
    tag = raw.get("tag") or raw.get("tag_name")
    if not isinstance(tag, str) or parse_version(tag) is None:
        return None
    assets = []
    for item in raw.get("assets") or []:
        if not isinstance(item, dict):
            continue
        name, url = item.get("name"), item.get("url") or item.get("browser_download_url")
        if isinstance(name, str) and isinstance(url, str):
            size = item.get("size")
            assets.append(Asset(name, size if isinstance(size, int) else 0, url))
    return Release(tag, tuple(assets))


def _get_json(url: str, timeout: float) -> object:
    import urllib.request

    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT, "Accept": "application/json",
        "ngrok-skip-browser-warning": "1",  # the online service sits behind an ngrok tunnel
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.load(response)


def fetch_latest_release(timeout: float = 8.0) -> Release:
    """The latest stable release: from the online service (cached there, so players don't use up
    GitHub's anonymous rate limit), else from GitHub directly."""
    import http.client

    from shared import friends_client

    sources = (friends_client.DIRECTORY_URL.rstrip("/") + "/release", GITHUB_RELEASE_URL)
    last = ""
    for url in sources:
        try:
            release = parse_release(_get_json(url, timeout))
        except (OSError, ValueError, http.client.HTTPException) as exc:  # URLError and bad JSON included
            last = f"{url}: {exc}"
            continue
        if release:
            return release
        last = f"{url}: unexpected answer"
    raise UpdateError("check", last)


def check_for_update(current: str = __version__, timeout: float = 8.0) -> Optional[Release]:
    """The latest release if it is newer than ``current``, else ``None``. Raises :class:`UpdateError`."""
    release = fetch_latest_release(timeout)
    return release if is_newer(release.tag, current) else None


def is_skipped(release: Release, skipped: str) -> bool:
    """True when the player chose "skip this version" for exactly this release."""
    if parse_version(skipped) is None:
        return False
    return not is_newer(release.tag, skipped) and not is_newer(skipped, release.tag)  # equal, ignoring "3.6" vs "3.6.0"


# ---------------------------------------------------------------------------
# This platform
# ---------------------------------------------------------------------------
def platform_asset_name(system: Optional[str] = None, machine: Optional[str] = None) -> Optional[str]:
    """Name of the release asset for this platform (the names the release workflow uploads), or ``None``."""
    system = system or platform.system()
    machine = (machine or platform.machine()).lower()
    if system == "Windows":
        return "Skakavi-Krompir-Windows.exe"
    if system == "Linux":
        arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(machine)
        return f"Skakavi-Krompir-Linux-{arch}" if arch else None
    return None


def current_executable(argv0: Optional[str] = None) -> Optional[str]:
    """Absolute path of the running game executable, or ``None`` when running from source."""
    path = os.path.abspath(argv0 or sys.argv[0])
    return path if os.path.isfile(path) and not path.lower().endswith((".py", ".pyw")) else None


def can_self_update() -> bool:
    """True for a compiled desktop build on a platform that has release assets."""
    from shared import dependencies, web

    return (not web.IS_WEB and dependencies.is_compiled() and platform_asset_name() is not None
            and current_executable() is not None)


def needs_admin(target: str, system: Optional[str] = None) -> bool:
    """True when replacing ``target`` needs an administrator password (a .deb install in /usr/local/bin)."""
    system = system or platform.system()
    return system == "Linux" and not os.access(os.path.dirname(os.path.abspath(target)), os.W_OK)


# ---------------------------------------------------------------------------
# Installing
# ---------------------------------------------------------------------------
def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _download(url: str, path: str, expected: int, progress: Optional[Progress]) -> None:
    import http.client
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    done = 0
    try:
        with urllib.request.urlopen(request, timeout=30) as response, open(path, "wb") as out:
            total = expected or int(response.headers.get("Content-Length") or 0)
            while chunk := response.read(CHUNK):
                out.write(chunk)
                done += len(chunk)
                if progress:
                    progress("download", done, total)
    except (OSError, ValueError, http.client.HTTPException) as exc:
        raise UpdateError("download", str(exc)) from exc
    if expected and done != expected:
        raise UpdateError("size", f"got {done} of {expected} bytes")


def _check_executable(path: str, system: str) -> None:
    """A cheap sanity check that the download is a program, not an error page."""
    magic = b"MZ" if system == "Windows" else b"\x7fELF"
    with open(path, "rb") as fh:
        if fh.read(len(magic)) != magic:
            raise UpdateError("invalid", "not an executable")


def _swap(staging: str, target: str, system: str) -> None:
    """Put ``staging`` in place of ``target`` (the running executable)."""
    if system == "Windows":  # a running .exe can be renamed but not overwritten
        old = target + ".old"
        _remove(old)
        try:
            os.replace(target, old)
        except OSError as exc:
            raise UpdateError("replace", str(exc)) from exc
        try:
            os.replace(staging, target)
        except OSError as exc:
            try:
                os.replace(old, target)  # put the working version back
            except OSError:
                pass
            raise UpdateError("replace", str(exc)) from exc
        return
    try:
        os.chmod(staging, 0o755)
        os.replace(staging, target)  # atomic, and fine while the old file is running
    except OSError as exc:
        raise UpdateError("replace", str(exc)) from exc


def install(release: Release, target: str, *, progress: Optional[Progress] = None,
            system: Optional[str] = None, machine: Optional[str] = None,
            which: Optional[Callable[[str], Optional[str]]] = None, run: Optional[Callable] = None) -> None:
    """Download ``release``'s build for this platform and replace the executable ``target`` with it.

    Blocking (run it in a thread); raises :class:`UpdateError`. ``system``, ``machine``, ``which`` and ``run``
    exist for the tests.
    """
    import shutil
    import subprocess
    from subprocess import DEVNULL

    which = which or shutil.which
    run = run or subprocess.run
    system = system or platform.system()
    name = platform_asset_name(system, machine)
    if name is None:
        raise UpdateError("unsupported", f"{system}/{machine or platform.machine()}")
    asset = release.asset(name)
    if asset is None:
        raise UpdateError("no_asset", name)
    target = os.path.abspath(target)
    if not os.path.isfile(target):
        raise UpdateError("unsupported", f"{target} is not a file")
    directory, base = os.path.dirname(target), os.path.basename(target)

    if os.access(directory, os.W_OK):  # stage beside the target so the final swap is one rename
        handle, staging = tempfile.mkstemp(prefix=f".{base}.", suffix=".new", dir=directory)
        os.close(handle)
        try:
            _download(asset.url, staging, asset.size, progress)
            _check_executable(staging, system)
            if progress:
                progress("install", 0, 0)
            _swap(staging, target, system)
        except BaseException:
            _remove(staging)
            raise
        return

    pkexec = which("pkexec") if system == "Linux" else None
    if not pkexec:
        raise UpdateError("not_writable", directory)
    handle, staging = tempfile.mkstemp(prefix="skakavi-update-")
    os.close(handle)
    try:
        _download(asset.url, staging, asset.size, progress)
        _check_executable(staging, system)
        if progress:
            progress("install", 0, 0)
        try:  # the polkit agent of the desktop asks for the password
            result = run([pkexec, "sh", "-c", 'install -m 0755 "$1" "$2"', "sh", staging, target],
                         stdin=DEVNULL, timeout=300)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise UpdateError("denied", str(exc)) from exc
        if result.returncode != 0:
            raise UpdateError("denied", f"pkexec exited with {result.returncode}")
    finally:
        _remove(staging)


def cleanup_leftovers(executable: Optional[str] = None) -> None:
    """Delete the ``.old`` copy a Windows update leaves behind (it could not be deleted while running)."""
    path = executable or current_executable()
    if path:
        _remove(path + ".old")


def relaunch(target: str, args: list[str]) -> None:
    """Start ``target`` as a new, independent process."""
    import subprocess
    from subprocess import DEVNULL

    env = {k: v for k, v in os.environ.items() if not k.startswith("NUITKA_ONEFILE")}
    kwargs: dict = {"env": env, "stdin": DEVNULL, "stdout": DEVNULL, "stderr": DEVNULL}
    if os.name == "nt":
        kwargs["creationflags"] = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    try:
        subprocess.Popen([target, *args], **kwargs)
    except OSError as exc:
        print(f"Could not start the updated game: {exc}", file=sys.stderr)


def schedule_relaunch(target: str, args: list[str]) -> None:
    """Start the updated game when this process exits (after it saved everything and closed its window)."""
    atexit.register(relaunch, target, list(args))


# ---------------------------------------------------------------------------
# Deprecated: the downloaded-script updater (kept for reference, no longer used by the game)
# ---------------------------------------------------------------------------
def select_asset_url(release_data, asset_name):
    """
    Return the exact browser_download_url for a release asset.

    This intentionally matches the full asset name instead of treating the
    Linux binary prefix as a loose substring, which would incorrectly match
    both the executable and the flatpak bundle in the same release.
    """
    for asset in release_data.get("assets", []):
        if asset.get("name") == asset_name:
            return asset.get("browser_download_url")
    return None


def start_update(game_executable_path):
    """Deprecated: use :func:`install`. Downloads and runs ``updater.sh`` / ``updater.bat`` from ``main``.

    Releases before the in-game updater call this and fetch the scripts from the ``main`` branch, so
    ``updater.sh`` and ``updater.bat`` must stay in the repository.
    """
    import subprocess
    import urllib.request
    from subprocess import DEVNULL

    warnings.warn("start_update is deprecated; use shared.updater.install", DeprecationWarning, stacklevel=2)
    popen_kwargs = {}
    if platform.system() == "Linux":
        url = f"https://raw.githubusercontent.com/{REPO}/main/updater.sh"
        file_extension = ".sh"
        run_command = ["bash"]
        popen_kwargs = {
            "stdin": DEVNULL,
            "stdout": DEVNULL,
            "stderr": DEVNULL,
            "preexec_fn": os.setsid,
        }
    elif platform.system() == "Windows":
        url = f"https://raw.githubusercontent.com/{REPO}/main/updater.bat"
        file_extension = ".bat"
        run_command = []  # .bat files can often be executed directly
    else:
        print(f"Updater not supported for OS: {platform.system()}", file=sys.stderr)
        return

    game_executable_path = os.path.abspath(game_executable_path)

    try:
        script_path = os.path.join(tempfile.gettempdir(), "updater" + file_extension)
        urllib.request.urlretrieve(url, script_path)
        if os.name == "posix":
            os.chmod(script_path, 0o755)
        subprocess.Popen(run_command + [script_path, game_executable_path], **popen_kwargs)
    except Exception as exc:
        print(f"An error occurred during the update process: {exc}", file=sys.stderr)
