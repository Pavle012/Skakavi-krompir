"""Update prompts: the background check at launch, the "update available" dialog and the manual check.

The pure logic (versions, downloading, replacing the executable) is in :mod:`shared.updater`. Only compiled
desktop builds can update themselves; from source and in the browser everything here does nothing.
"""

from __future__ import annotations

import sys
import threading
from typing import Optional

from game import loading, menus, pygame_ui, settings
from game.i18n import t
from shared import updater
from shared.version import __version__

_lock = threading.Lock()
_offer: Optional[updater.Release] = None  # a newer release the launch check found and nobody has been asked about yet


def start_background_check() -> None:
    """Look for a newer release without holding anything up (the answer arrives while the main menu shows)."""
    if not updater.can_self_update():
        return
    updater.cleanup_leftovers()  # the old copy a Windows update leaves behind, whether or not we check again
    if not settings.get("check_updates"):
        return
    threading.Thread(target=_background_check, args=(settings.get("skipped_update"),), daemon=True).start()


def _background_check(skipped: str) -> None:
    global _offer
    try:
        release = updater.check_for_update()
    except updater.UpdateError as exc:  # offline or GitHub is down: stay quiet, it is only a convenience
        print(f"[Update] check failed: {exc}")
        return
    if release and not updater.is_skipped(release, skipped):
        with _lock:
            _offer = release


def pending() -> bool:
    """True while the launch check has found an update that has not been shown yet."""
    with _lock:
        return _offer is not None


def take_offer() -> Optional[updater.Release]:
    """The release found by the launch check (only once; ``None`` when there is nothing to show)."""
    global _offer
    with _lock:
        release, _offer = _offer, None
    return release


async def prompt(release: updater.Release, allow_skip: bool = True) -> None:
    """Ask whether to install ``release``. "Update now" installs it and restarts the game."""

    async def on_install():
        await install(release)  # exits the game when it works
        return "failed"  # it did not (the reason was shown): back to the menu

    def on_skip():
        settings.set_value("skipped_update", release.tag)
        return "skipped"

    lines = [t("update.available", new=release.version, current=__version__)]
    target = updater.current_executable()
    if target and updater.needs_admin(target):
        lines.append(t("update.admin_note"))
    buttons = [menus.button(t("update.install"), pygame_ui.BTN_GREEN, on_install),
               menus.button(t("update.later"), pygame_ui.BTN_BLUE, lambda: "later")]
    if allow_skip:
        buttons.append(menus.button(t("update.skip"), pygame_ui.BTN_ORANGE, on_skip))
    await menus.run_overlay(t("update.title"), lines, buttons, on_esc=lambda: "later")


async def install(release: updater.Release) -> None:
    """Download and install ``release`` with a progress screen, then end the process (the new build starts
    once it has exited). If something goes wrong the reason is shown and this returns."""
    target = updater.current_executable()
    state = {"text": t("update.downloading", percent=0)}

    def progress(stage: str, done: int, total: int) -> None:  # runs in the worker thread
        if stage == "install":
            state["text"] = t("update.installing")
        elif total:
            state["text"] = t("update.downloading", percent=min(100, done * 100 // total))

    try:
        if target is None:
            raise updater.UpdateError("unsupported", "no executable")
        await loading.run(lambda: updater.install(release, target, progress=progress), message=lambda: state["text"])
    except updater.UpdateError as exc:
        print(f"[Update] failed: {exc}")
        await menus.message(t("update.failed_title"), [t(f"update.err_{exc.code}"), t("update.manual"), updater.RELEASES_PAGE],
                            error=True)
        return
    updater.schedule_relaunch(target, sys.argv[1:])
    raise SystemExit(0)  # App.run saves everything on the way out


async def check_now() -> None:
    """The "Check for updates" button in Settings: always answers, and offers the update if there is one."""
    try:
        release = await loading.run(updater.check_for_update, message=t("update.checking"))
    except updater.UpdateError as exc:
        print(f"[Update] check failed: {exc}")
        await menus.message(t("update.title"), [t("update.err_check")], error=True)
        return
    if release is None:
        await menus.message(t("update.title"), [t("update.up_to_date", version=__version__)])
    else:
        await prompt(release, allow_skip=False)  # Settings saves its own copy of the values on close, so no "skip" here
