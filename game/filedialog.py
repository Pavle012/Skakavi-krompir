"""Desktop file dialogs, always in a separate process.

A dialog opened inside the game process blocks the game loop (the window is reported as unresponsive) and
fights SDL for the mouse and keyboard. On Linux the desktop's own dialog is used (kdialog or zenity);
everywhere else, or when neither is installed, a tkinter dialog runs in a child process.

This module must not import pygame: the child process imports it.
"""

from __future__ import annotations

import multiprocessing
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from typing import IO, Any, Optional

FileTypes = Sequence[tuple[str, str]]  # (label, "*.png *.jpg")


def _patterns(patterns: str) -> str:
    return "*" if patterns == "*.*" else patterns


def native_command(
    title: str, filetypes: FileTypes, env: Optional[dict[str, str]] = None,
    platform: str = sys.platform, which: Callable[[str], Optional[str]] = shutil.which,
) -> Optional[list[str]]:
    """The command for the desktop's own dialog, or ``None`` if there is none to run."""
    if not platform.startswith("linux"):
        return None
    env = dict(os.environ) if env is None else env
    kde = "KDE" in env.get("XDG_CURRENT_DESKTOP", "").upper()
    for name in ("kdialog", "zenity") if kde else ("zenity", "kdialog"):
        exe = which(name)
        if not exe:
            continue
        if name == "kdialog":
            filters = "\n".join(f"{label.replace('*', '').strip() or 'All files'} ({_patterns(p)})"
                                for label, p in filetypes)
            return [exe, "--title", title, "--getopenfilename", os.path.expanduser("~"), filters]
        return [exe, "--file-selection", f"--title={title}"] + [
            f"--file-filter={label} | {_patterns(p)}" for label, p in filetypes]
    return None


def _tk_child(conn: Any, title: str, filetypes: FileTypes) -> None:
    """Runs in the child process: send ``(ok, path or error)`` back."""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askopenfilename(title=title, filetypes=list(filetypes))
        root.destroy()
        conn.send((True, path or ""))
    except Exception as exc:  # tkinter missing or no display
        conn.send((False, str(exc)))


class Picker:
    """One dialog: ``start()`` it, call ``poll()`` every frame, ``close()`` when done."""

    def __init__(self, title: str, filetypes: FileTypes):
        self.title = title
        self.filetypes = tuple(filetypes)
        self.failed = False  # no dialog could be shown at all
        self._proc: Optional[subprocess.Popen[bytes]] = None
        self._output: Optional[IO[bytes]] = None
        self._child: Optional[multiprocessing.process.BaseProcess] = None
        self._conn: Any = None

    def start(self) -> None:
        command = native_command(self.title, self.filetypes)
        if command:
            try:
                self._output = tempfile.TemporaryFile()  # not a pipe: it can never fill up and stall
                self._proc = subprocess.Popen(command, stdout=self._output, stderr=subprocess.DEVNULL)
                return
            except OSError as exc:
                print(f"File dialog error: {exc}")
        self._start_tk()

    def _start_tk(self) -> None:
        try:
            context = multiprocessing.get_context("spawn")  # never fork a process that holds a display
            self._conn, child_conn = context.Pipe(duplex=False)
            child = context.Process(target=_tk_child, args=(child_conn, self.title, self.filetypes), daemon=True)
            child.start()
            child_conn.close()
            self._child = child
        except (OSError, RuntimeError) as exc:
            print(f"File dialog error: {exc}")
            self.failed = True

    def poll(self) -> Optional[str]:
        """``None`` while the dialog is open (or if it failed), else the chosen path ('' if cancelled)."""
        if self._proc is not None:
            code = self._proc.poll()
            if code is None:
                return None
            self._proc = None
            if code in (0, 1) and self._output is not None:  # 1: the user cancelled
                self._output.seek(0)
                text = os.fsdecode(self._output.read()).rstrip("\n")
                return text if code == 0 else ""
            self._start_tk()  # the native dialog broke: try the other one
            return None
        if self._conn is None or not self._conn.poll():
            return None
        try:
            ok, value = self._conn.recv()
        except (EOFError, OSError):
            ok, value = False, "the dialog process exited"
        self._conn.close()
        self._conn = None
        if ok:
            return str(value)
        print(f"File dialog error: {value}")
        self.failed = True
        return None

    def close(self) -> None:
        """Close the dialog if it is still open."""
        if self._proc is not None:
            self._proc.terminate()
            self._proc.wait()
            self._proc = None
        if self._child is not None:
            if self._conn is not None:  # still open (otherwise it is already on its way out)
                self._child.terminate()
            self._child.join(2)
            self._child = None
        if self._conn is not None:
            self._conn.close()
            self._conn = None
        if self._output is not None:
            self._output.close()
            self._output = None
