# Skakavi Krompir 3

A Flappy Bird-like game about a jumping potato.

<!-- markdownlint-disable MD033 -->
<p align="right">
  <a href="https://github.com/Pavle012/Skakavi-krompir/actions/workflows/ci.yml">
    <img src="https://github.com/Pavle012/Skakavi-krompir/actions/workflows/ci.yml/badge.svg" alt="CI">
  </a>
  <a href="https://github.com/Pavle012/Skakavi-krompir/actions/workflows/buildalpha.yml">
    <img src="https://github.com/Pavle012/Skakavi-krompir/actions/workflows/buildalpha.yml/badge.svg" alt="Build alpha">
  </a>
</p>

## Download

The latest stable version is on the [Releases](https://github.com/Pavle012/Skakavi-krompir/releases) page.
Nightly (alpha) binaries: [Nightly.link](https://nightly.link/Pavle012/Skakavi-krompir/workflows/buildalpha/main?preview).

## Running from source

```bash
git clone https://github.com/Pavle012/Skakavi-krompir
cd Skakavi-krompir
python3 main.py        # creates .venv and installs requirements.txt on first run
```

`main.py` never touches your system Python: dependencies are installed into `.venv`.
To manage the environment yourself: `pip install -r requirements.txt` and run `python3 game/main.py`.
Options: `--data-dir PATH` keeps settings, scores and replays in a custom folder.

## What's new in version 3

- **Fixed-timestep simulation** (`game/sim.py`): physics runs at 60 Hz regardless of frame rate; rendering is
  interpolated, so high-refresh monitors are smooth. The logical playfield is 800x600 and scales to any window
  size or fullscreen (F11 / Alt+Enter).
- **Verified leaderboard**: the game submits your *inputs*; the server re-simulates them and records the score it
  computes itself. Leaderboards exist per mode and difficulty, plus a **Daily Challenge** with a shared seed.
- **Replays & ghosts**: watch any saved replay (pause, speed, seek) or *Race* a ghost of it. The daily challenge
  automatically races your best run of the day.
- **Record celebration**: beating your personal best or the world record plays a celebration animation instead of
  the usual physics tumble.
- **Animated menus**, 3-2-1 countdown after pausing, auto-pause when the window loses focus.
- **Controls**: rebindable keys, gamepad (any button jumps) and touch (taps act as clicks).
- **Languages**: English and Serbian (Latin).
- **Difficulty presets** now change the real gap size, spacing, gravity and speed ramp; pipe gaps vary more,
  with occasional big swings.
- **Accounts**: optional online accounts (hashed passwords, session tokens) are needed for friends and chat.
  Guests can still play, post verified scores and host or join lobbies.
- Removed: modding API, the Kivy/Android port (see git tag `kivy-archive`), Flatpak packaging.

### Ranked vs. custom physics

Scores are ranked only for **Classic** and **Time Attack** with the default speed/jump/ramp settings. Changing
those in *Settings > Custom physics* is fine for fun, but those runs stay local.

### Behaviour changes worth knowing

- Score bonuses from powerups now actually count (previously the next frame overwrote them).
- Zen mode is now scorable: use *Finish run* from the pause menu.
- *Reset Settings* only resets settings; scores, replays and your account are kept.
- Old replays (v2 and earlier) used a different physics model and can't be played back.
- Multiplayer lobbies always use the standard configuration so everyone sees the same world.

## Discord Rich Presence

The desktop build can show your current menu, game mode, score, replay or multiplayer-lobby status in Discord via
the Discord desktop client's local RPC connection (no sign-in required). While a lobby is open, friends can use
Discord's Join action to connect. Enabled by default; turn it off in **Settings** (takes effect after a restart).

## Online service (self-hosting)

`server.py` is a FastAPI app (accounts, friends, chat, lobbies, verified scores). Run it from the repo root:

```bash
pip install -r requirements.txt -r requirements-server.txt
uvicorn server:app --host 0.0.0.0 --port 8000
```

Set `SKAKAVI_DB` to change the SQLite path (default `scores.db`). Existing plaintext passwords are hashed
automatically on startup; old unverified leaderboard rows are kept but hidden. The client's server URL lives in
`shared/friends_client.py` (`DIRECTORY_URL`).

## Development

```bash
pip install -r requirements-dev.txt
ruff check .                                         # lint
mypy                                                 # type-check the pure modules
SDL_VIDEODRIVER=dummy python -m unittest discover -s tests -p 'test_*.py'
./build.sh                                           # Nuitka binary into dist/
```

Layout: `game/` (client: `sim.py` is the pure simulation shared with the server), `shared/` (networking,
paths, updater), `server.py`, `tools/` (dev helpers), `tests/`, `assets/`.
CI (`.github/workflows/ci.yml`) runs lint, type checks and tests on every push; `buildontag.yml` runs them
before building a release.
