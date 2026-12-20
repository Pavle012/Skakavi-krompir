# AGENTS

## Project snapshot

- Skakavi Krompir 3: a Pygame-ce Flappy Bird-like game. See [README.md](README.md) for the overview.
- Client code is in [game](game); entry point [game/main.py](game/main.py) (the Nuitka build target). The root
  [main.py](main.py) is a launcher that creates `.venv` and installs `requirements.txt` when run from source.
- [game/sim.py](game/sim.py) is the **authoritative gameplay simulation**: pure Python, fixed 60 Hz steps,
  deterministic from a seed + jump inputs. Both the client and [server.py](server.py) use it (the server
  re-simulates submitted replays to verify scores). It must not import pygame, use the global `random`, or
  depend on wall-clock time.
- Shared utilities are in [shared](shared); [server.py](server.py) is the FastAPI online service.
- The Kivy port, modding API and Flatpak packaging were removed in v3 (Kivy lives on at git tag `kivy-archive`).

## Working conventions

- Gameplay changes go in `game/sim.py` (and must keep `tests/test_sim.py` green); drawing goes in
  `game/render.py`; screens in `game/menus.py`; the loop and orchestration in `game/app.py`.
- All window/canvas/mouse handling goes through [game/display.py](game/display.py) (`display.events()`,
  `display.mouse_pos()`, `display.canvas()`, `display.present()`); never call `pygame.event.get()` or
  `pygame.display.flip()` directly. The canvas is reallocated when the window resizes, so re-fetch it every frame.
- Drawing is resolution independent ([game/gfx.py](game/gfx.py)): at any render scale other than 1 the canvas is a
  `gfx.Hi` surface of real pixels that code still addresses in logical units. So draw with `gfx.rect/circle/line/...`
  (never `pygame.draw`, a test enforces it), make offscreen drawing targets with `gfx.surface(size, flags)` (never
  `pygame.Surface` for something you draw text or shapes on and blit to the canvas), resize with
  `gfx.smoothscale/rotate/rotozoom/sharp`, and get fonts from `fonts.font()` only. Never blit a `Hi` onto an ordinary
  `Surface`. Caches of surfaces go in `gfx.scaled_cache({})` so they are dropped when the scale changes.
- Visual-only randomness uses its own `random.Random`, never the simulation's RNG.
- User-visible text goes through `t("key")` ([game/i18n.py](game/i18n.py)); add keys to **both**
  `game/lang/en.py` and `game/lang/sr.py` (`tests/test_i18n.py` enforces this).
- Settings are typed and validated in [game/settings.py](game/settings.py); add new ones to `SCHEMA`.
- Preserve exact matching semantics for release assets and updater behavior; see
  [shared/updater.py](shared/updater.py), [tests/test_updater.py](tests/test_updater.py) and
  [tests/test_updater_asset_filter.py](tests/test_updater_asset_filter.py). Release asset names
  (`Skakavi-Krompir-Windows.exe`, `Skakavi-Krompir-Linux-amd64`/`-arm64`) are part of the updater contract.
- The game updates itself: [shared/updater.py](shared/updater.py) is the pure logic (no pygame), the prompts are in
  [game/updates.py](game/updates.py). `updater.sh` / `updater.bat` are deprecated but must stay: releases from before
  the in-game updater download them from `main`.
- The settings screen shows each `section` row of its definition list as a category (see `draw_settings_screen`).
- Do not modify generated build output or release artifacts unless the task requires it.

## Commands

- Install everything for development: `pip install -r requirements-dev.txt` (release builds need only `requirements-build.txt`)
- Tests: `SDL_VIDEODRIVER=dummy python -m unittest discover -s tests -p 'test_*.py' -q`
- Lint / types: `ruff check .` and `mypy`
- Run the game from source: `python3 main.py`
- Run the online service: `uvicorn server:app` (from the repo root)
- Build the packaged binary: `./build.sh`

## Useful files

- [game/sim.py](game/sim.py), [game/app.py](game/app.py), [server.py](server.py)
- [game/settings.py](game/settings.py), [game/i18n.py](game/i18n.py)
- [.github/workflows/ci.yml](.github/workflows/ci.yml)
