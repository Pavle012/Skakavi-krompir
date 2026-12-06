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
- **Powerup effects**: animated pickups with per-type icons, a glass shield bubble, speed lines and afterimages,
  a slow-motion clock ring, and an effect HUD with draining timers.
- **Controls**: rebindable keys, gamepad (any button jumps) and touch (taps act as clicks).
- **Languages**: English and Serbian (Latin).
- **Difficulty presets** now change the real gap size, spacing, gravity and speed ramp; pipe gaps vary more,
  with occasional big swings.
- **Accounts**: optional online accounts (hashed passwords, session tokens) are needed for friends and chat.
  Guests can still play, post verified scores and host or join lobbies.
- Removed: modding API, Zen mode, custom physics settings, the Kivy/Android port (see git tag `kivy-archive`), Flatpak packaging.

### Fair play

Physics (speed, jump, gravity ramp) are fixed in code and cannot be changed in the settings or the settings file,
so every score is comparable. Only the **difficulty** and the **mode** (Classic / Time Attack) are choices, and each
combination has its own leaderboard. The server re-simulates every submitted run and ignores any physics a client
claims.

### Behaviour changes worth knowing

- Score bonuses from powerups now actually count (previously the next frame overwrote them).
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
automatically on startup; old unverified leaderboard rows are kept but hidden.

**The server must run from a full checkout** (it imports `game/sim.py`), not from a copied `server.py`.
`deploy/skakavi-records.service` is a ready-made systemd unit; setup:

```bash
cd ~/Skakavi-krompir && git pull
python3 -m venv .venv && .venv/bin/pip install -r requirements-server.txt
cp ~/mcservers/records-server/scores.db ~/mcservers/records-server/scores.db.bak   # one-off backup
sudo cp deploy/skakavi-records.service /etc/systemd/system/ && sudo systemctl daemon-reload
sudo systemctl enable --now skakavi-records && journalctl -u skakavi-records -f
``` The client's server URL lives in
`shared/friends_client.py` (`DIRECTORY_URL`).

## Development

```bash
pip install -r requirements-dev.txt        # tests, lint, types, server + build tools
ruff check .                                         # lint
mypy                                                 # type-check the pure modules
SDL_VIDEODRIVER=dummy python -m unittest discover -s tests -p 'test_*.py'
./build.sh                                           # Nuitka binary (uses requirements-build.txt)
```

Layout: `game/` (client: `sim.py` is the pure simulation shared with the server), `shared/` (networking,
paths, updater), `server.py`, `tools/` (dev helpers), `tests/`, `assets/`.
CI (`.github/workflows/ci.yml`) runs lint, type checks and tests on every push; `buildontag.yml` runs them
before building a release.
