#!/usr/bin/env python3
"""Launcher for running Skakavi Krompir 3 from source.

On first use it creates ``.venv`` and installs ``requirements.txt`` into it (so it
also works on systems with an "externally managed" Python), then starts the game.
Compiled releases do not need this file.
"""

import importlib.util
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
VENV = os.path.join(ROOT, ".venv")
REQUIRED_MODULES = ("pygame", "pymunk", "requests", "PIL", "websocket")


def _missing_modules() -> list[str]:
    return [m for m in REQUIRED_MODULES if importlib.util.find_spec(m) is None]


def _venv_python() -> str:
    sub = "Scripts" if os.name == "nt" else "bin"
    return os.path.join(VENV, sub, "python.exe" if os.name == "nt" else "python")


def _bootstrap_and_restart() -> None:
    if os.environ.get("SKAKAVI_BOOTSTRAPPED"):
        sys.exit(f"Missing dependencies even after setup: {', '.join(_missing_modules())}. "
                 f"Try: {_venv_python()} -m pip install -r requirements.txt")
    if not os.path.exists(_venv_python()):
        print("Creating virtual environment in .venv ...", flush=True)
        subprocess.check_call([sys.executable, "-m", "venv", VENV])
    print("Installing dependencies (one time) ...", flush=True)
    subprocess.check_call([_venv_python(), "-m", "pip", "install", "-q", "-r", os.path.join(ROOT, "requirements.txt")])
    env = dict(os.environ, SKAKAVI_BOOTSTRAPPED="1")
    sys.exit(subprocess.call([_venv_python(), os.path.abspath(__file__), *sys.argv[1:]], env=env))


def main() -> None:
    os.chdir(ROOT)
    sys.path.insert(0, ROOT)
    if _missing_modules():
        _bootstrap_and_restart()
    from game.main import main as game_main
    game_main()


if __name__ == "__main__":
    main()
