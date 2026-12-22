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

## Instant play

Play on [skakavi-krompir.kubabin.dev](https://skakavi-krompir.kubabin.dev)

## Download

The latest stable version is on the [Releases](https://github.com/Pavle012/Skakavi-krompir/releases) page.
Nightly (alpha) binaries: [Nightly.link](https://nightly.link/Pavle012/Skakavi-krompir/workflows/buildalpha/main?preview).

## Updating

The compiled game (Windows and Linux) checks for a newer stable release in the background when it starts. If
there is one, the main menu asks whether to **Update now**, **Later**, or **Skip this version**; updating
downloads the build for your system, replaces the game and restarts it. On Linux a copy installed from the
`.deb` (in `/usr/local/bin`) asks for your password, because that folder is not yours to write to. Nightly
(alpha) builds are never offered.

*Settings > About & Updates* shows the version, has a **Check for updates now** button and a switch to turn the
check at launch off. When running from source, updates are done with `git pull`.

## Android

Releases include `Skakavi-Krompir-Android.apk` (Android 7 or newer). Everything needed to play is inside it, so it
works offline; accounts, leaderboards and multiplayer need a connection. Scores made offline with an account are
saved to it at the next launch with a connection, but don't appear on the public leaderboard.

Build it with `python tools/build_android.py` (needs a JDK and the Android SDK). CI builds it on every push to
`main`. To let new versions install over old ones, create a signing key once, keep a backup of it, and add the
repository secrets `ANDROID_KEYSTORE_BASE64` (`base64 -w0 skakavi.jks`) and `ANDROID_KEYSTORE_PASSWORD`:

```bash
keytool -genkeypair -keystore skakavi.jks -alias skakavi -keyalg RSA -keysize 4096 -validity 10000 -dname "CN=Pavle012"
```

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
  interpolated, so high-refresh monitors are smooth.
- **Native-resolution rendering, like before v3**: the game is drawn at the window's real size, so a bigger window
  shows more of the course ahead instead of stretching a small picture. *Settings > Render scale* zooms everything:
  `1x` is pixel-for-pixel, then `1.5x`, `2x`, ... up to `4x` in 0.5 steps (the window resizes to match), or
  *Fit window* for the old stretch-to-fit behaviour. The playfield is always 600 px tall (extra height shows
  out-of-bounds bands) and the view is capped at 1600x1200, so nobody gets a big vision advantage.
  Every scale is drawn **sharp**: the canvas holds the window's real pixels and text, shapes and the potato are
  rendered at that size (see `game/gfx.py`) instead of a small picture being magnified.
  In the browser, *Settings > Sharp graphics* (on by default) does the same: the page is drawn at its real
  pixel size, up to about full HD; turn it off on a slow computer to get the old small, stretched canvas back.
- **Rising Oil**: a platformer mode, solo (daily level, local best) or a multiplayer race. Climb out of the fryer
  with wall-jumps, grab rockets, shields and sabotage pickups; the last potato out of the oil wins the round and
  three rounds take the match. In a lobby the host picks it with *Change mode*.
- **Verified leaderboard**: the game submits your *inputs*; the server re-simulates them and records the score it
  computes itself. Leaderboards exist per mode and difficulty, plus a **Daily Challenge** with a shared seed.
- **Watch friends and strangers play**: any signed-in player's solo game (Classic, Time Attack, Daily, Rising Oil) can be
  watched live by anyone online: click their potato in the main menu.
- **Replays & ghosts**: watch any saved replay (pause, speed, seek) or *Race* a ghost of it. The daily challenge
  automatically races your best run of the day.
- **Record celebration**: beating your personal best or the world record plays a celebration animation instead of
  the usual physics tumble.
- **Animated menus**, 3-2-1 countdown after pausing, auto-pause when the window loses focus.
- **Powerup effects**: animated pickups with per-type icons, a glass shield bubble, speed lines and afterimages,
  a slow-motion clock ring, and an effect HUD with draining timers.
- **Controls**: rebindable keys, gamepad (any button jumps) and touch (taps act as clicks).
- **Languages**: English and Serbian (Latin).
- **Updates on launch**: the game offers new releases itself (see [Updating](#updating)); the *Update* button in the
  pause menu is gone.
- **Settings in categories**: a bigger Settings window with a category list (Gameplay, Display, Controls, Audio,
  General, Custom Assets, About & Updates).
- **Difficulty presets** now change the real gap size, spacing, gravity and speed ramp; pipe gaps vary more,
  with occasional big swings.
- **Redesigned main menu**: a single *Play* button opens Classic / Daily Challenge / Rising Oil. Everyone who is online floats around the sky as their own potato (their custom skin, and yours too); click one for a card with *Add friend*, *Accept* or *Invite* (inviting a friend opens a lobby right away and sends the invite). A corner bell shows missed friend requests and game invites with accept/deny buttons, and popups announce invites, friend requests and friends coming online. Keyboard: `O` online players, `N` notifications.
- **Accounts**: optional online accounts (hashed passwords, session tokens) are needed for friends and chat.
  Guests can still play, post verified scores and host or join lobbies.
- Removed: modding API, Zen mode, custom physics settings, the Kivy/Android port (see git tag `kivy-archive`), Flatpak packaging.

### Fair play

Physics (speed 4, jump 10, plus the gravity and speed ramp of each difficulty) are fixed in code and cannot be changed in the settings or the settings file,
so every score is comparable. Only the **difficulty** and the **mode** (Classic / Time Attack) are choices, and each
combination has its own leaderboard. The server re-simulates every submitted run and ignores any physics a client
claims.

### Behaviour changes worth knowing

- Score bonuses from powerups now actually count (previously the next frame overwrote them).
- *Reset Settings* only resets settings; scores, replays and your account are kept.
- Old replays (v2 and earlier) used a different physics model and can't be played back.
- Multiplayer lobbies always use the standard configuration so everyone sees the same world.

## Cloud save

With an account (online checkbox on the name screen), settings, scores, achievements, replays and custom
potato/sounds/font are stored on the server and follow you between devices. The device keeps only the login, and
only if you tick *remember me*. Without an account nothing is kept after you close the game.

Upgrading: the first sign-in to an account with no cloud data uploads what an older version saved on this computer.
The old files are left where they were. **Update the server before the clients.**

## Web version

The game also runs in the browser (Pygbag), including on phones. `server.py` serves it, together with the API,
on port **28437** (`SKAKAVI_WEB_PORT`, `0` to turn it off) once it has been built:

```bash
pip install -r requirements-server.txt
python tools/build_web.py
```

Point your reverse proxy or tunnel at that port. The browser downloads the Python runtime from the Pygbag CDN.

*Settings > Show FPS* shows the frame rate, and *Settings > Effects > Low* is there for very slow computers.
The web version also has a *Get desktop app* button that lists the latest release (the server asks GitHub and
caches the answer).

## Multiplayer lobbies

- **Open lobbies**: *Multiplayer > Quick Play* joins the best public lobby, *Open Lobbies* lists them all. Hosts can flip
  their lobby between *Open* and *Private* in the lobby screen (lobbies created by inviting a friend start private).
  Someone who joins while a round is running watches it until the next one (Rising Oil: they climb in at the average height
  of the others).
- **Invite links**: *Copy invite link* in the lobby gives a link that opens the browser version straight into that lobby
  (it asks for a name first, no account needed). *Join with Code* also accepts a pasted link.
- **Watching**: a friend who is hosting has a *Watch* button on their potato in the main menu, in the online players list
  and in *Friends' Games*. Watchers are not players: they see the round from an alive player's view and change nothing.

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

Set `SKAKAVI_DB` to change the SQLite path (default `scores.db`). Set `SKAKAVI_WEB_URL` to the public address of the
browser version (for example `https://play.example.com`) so that desktop players can copy invite links to it; without it the
lobby code is copied instead. Existing plaintext passwords are hashed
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
