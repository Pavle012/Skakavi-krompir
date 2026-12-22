"""Skakavi Krompir 3 - application: boot, main menu and the fixed-timestep game loop."""

from __future__ import annotations

import asyncio
import atexit
import json
import math
import os
import time
from dataclasses import dataclass
from typing import Optional

import pygame

from game import (
    achievements,
    cloud,
    controls,
    deathfx,
    display,
    fonts,
    fx,
    gfx,
    loading,
    menus,
    mpview,
    namecheck,
    oilmode,
    options,
    particles,
    powerfx,
    pygame_ui,
    records,
    render,
    replays,
    scores,
    settings,
    sim,
    social,
    updates,
    watch,
)
from game.i18n import set_language, t
from shared import dependencies, friends_client, live, multiplayer, web
from shared.discord_presence import DiscordPresence
from shared.version import GAME_NAME

WR_REFRESH_SECONDS = 60


@dataclass
class RunSetup:
    """What to play: a live run, a replay to watch, or a run racing a ghost."""

    cfg: sim.RunConfig
    replay: Optional[dict] = None
    ghost: Optional[dict] = None
    day: Optional[str] = None
    multiplayer: bool = False
    oil: bool = False
    spectate: bool = False          # multiplayer: watch the round instead of playing it (watchers, and late joiners)
    start_height: float = 0.0       # Rising Oil: arrive in a round that is already running, at this height


class App:
    def __init__(self):
        self.name = "Unnamed"
        self.pending_join: Optional[str] = None   # lobby id from an invite link (browser)
        self.clock = pygame.time.Clock()
        self.discord = DiscordPresence(enabled=False)
        self.controls: Optional[controls.Controls] = None
        self.achievements: Optional[achievements.AchievementManager] = None
        self.potato: Optional[pygame.Surface] = None
        self.default_potato: Optional[pygame.Surface] = None  # the bundled potato (players without a skin)
        self.sprites: Optional[render.SpriteCache] = None
        self.potato_png: Optional[bytes] = None            # our potato as a small PNG, sent to multiplayer lobbies
        self.remote_skins: Optional[mpview.RemoteSkins] = None  # other players' potatoes
        self.menu_bg: Optional[fx.AmbientBackground] = None
        self.social = social.Hub()  # who is online, popups, missed notifications
        self.live_publisher: Optional[live.Publisher] = None  # our solo game, for whoever watches
        self.menu_scene: Optional[social.PotatoSky] = None
        self.powerup_types: list = []
        self.sounds: dict[str, Optional[pygame.mixer.Sound]] = {}
        self.mp_client: Optional[multiplayer.GameClient] = None
        self.mp_host: Optional[multiplayer.SessionHost] = None
        self.wr_cache: dict[tuple, tuple[float, Optional[int]]] = {}
        self.submit_text = ""
        self.server_warning = ""  # set when the online service runs different game rules

    # ------------------------------------------------------------------
    # Boot / shutdown
    # ------------------------------------------------------------------
    async def boot(self) -> None:
        if web.IS_WEB:
            web.setup()
        cloud.start()  # from here on the data folder is temporary; only the login stays on the device
        dependencies.install_configs()
        dependencies.load_global_icon_pil()

        pygame.init()
        try:
            pygame.mixer.init()
        except pygame.error as exc:
            print(f"Audio unavailable: {exc}")
        s = settings.load()
        set_language(s["language"])
        self._create_display()
        display.on_frame = cloud.tick
        pygame.display.set_caption(GAME_NAME)

        self.controls = controls.Controls()
        self._load_potato()
        self.powerup_types = sim.load_powerup_types(dependencies.get_assets_dir())

        login = friends_client.remembered_login()
        name = login.get("name") or login.get("username")
        if name and login.get("token") and not await loading.run(
                friends_client.restore_session, login.get("username", ""), message=t("loading.signing_in")):
            name = None  # the server no longer accepts the saved login
        link = friends_client.parse_join_code(web.location_hash()) if web.IS_WEB and friends_client.JOIN_KEY in web.location_hash() else ""
        if link:
            self.pending_join = link
            web.clear_location_hash()  # so reloading the page does not join again
        self.name = name or await namecheck.getname()  # for an invite link this asks for the name to join with
        await menus.sync_cloud(self) if friends_client.is_signed_in() else self.load_profile()

        self.discord = DiscordPresence(enabled=settings.get("discord_rich_presence") and not web.IS_WEB)
        self.discord.start()
        atexit.register(self.discord.stop)
        web.spawn(self._check_server_version)
        updates.start_background_check()  # desktop builds: the answer shows up as a prompt on the main menu

    def load_profile(self) -> None:
        """Apply the player's settings, custom assets and achievements (again after signing in)."""
        set_language(settings.load()["language"])
        fonts.clear()
        self.apply_settings()
        self._load_sounds()
        self._play_music()
        self.achievements = achievements.AchievementManager()

    @property
    def screen(self) -> pygame.Surface:
        """The current canvas (it is reallocated when the window size changes, so never cache it)."""
        return display.canvas()

    def _create_display(self) -> None:
        s = settings.load()
        display.init(fullscreen=bool(s["fullscreen"]), scale=float(s["ui_scale"]), sharp=bool(s["sharp"]))

    def _load_potato(self) -> None:
        image = pygame.image.load(dependencies.get_potato_path()).convert_alpha()
        self.potato = pygame.transform.smoothscale(image, (sim.SPRITE_W, sim.SPRITE_H))
        pygame.display.set_icon(self.potato)
        self.sprites = render.SpriteCache(self.potato, source=image)
        self.potato_png = mpview.encode_skin(self.potato)
        try:  # players who didn't send a skin are drawn with the bundled potato, never with ours
            default_full = pygame.image.load(dependencies.resource_path("assets/potato.png")).convert_alpha()
            default = pygame.transform.smoothscale(default_full, (sim.SPRITE_W, sim.SPRITE_H))
        except (pygame.error, FileNotFoundError):
            default_full, default = image, self.potato
        self.default_potato = default
        self.remote_skins = mpview.RemoteSkins(render.SpriteCache(default, source=default_full))

    def _load_sounds(self) -> None:
        for stem in ("jump", "death", "score", "powerup"):
            path = dependencies.find_sound(stem)
            try:
                self.sounds[stem] = pygame.mixer.Sound(path) if path and pygame.mixer.get_init() else None
            except pygame.error:
                self.sounds[stem] = None

    def _play_music(self) -> None:
        if not pygame.mixer.get_init():
            return
        path = dependencies.find_sound("music")
        if not path:
            return
        try:
            pygame.mixer.music.load(path)
            pygame.mixer.music.play(-1)
        except pygame.error:
            return
        self._apply_volume()

    def _apply_volume(self) -> None:
        if pygame.mixer.get_init():
            s = settings.load()
            pygame.mixer.music.set_volume(0 if s["muted"] else s["volume"] * 0.5)

    def play_sound(self, name: str) -> None:
        sound = self.sounds.get(name)
        s = settings.load()
        if sound and not s["muted"]:
            sound.set_volume(s["volume"])
            sound.play()

    def apply_settings(self) -> None:
        """Re-apply settings that take effect immediately after the settings screen closes."""
        s = settings.load()
        display.show_fps = s["show_fps"]
        self.controls.refresh()
        self._apply_volume()
        self._load_potato()
        self.menu_bg = None  # rebuilt for the current canvas size
        display.set_scale(float(s["ui_scale"]))
        display.set_sharp(bool(s["sharp"]))
        display.set_fullscreen(bool(s["fullscreen"]))

    def toggle_fullscreen(self) -> None:
        settings.set_value("fullscreen", display.toggle_fullscreen())

    def leave_multiplayer(self) -> None:
        if self.mp_client:
            self.mp_client.disconnect()
            self.mp_client = None
        if self.mp_host:
            self.mp_host.stop()
            self.mp_host = None

    def shutdown(self) -> None:
        self.leave_multiplayer()
        cloud.push(wait=True)
        self.dump_status("Stopped", 0, "stopped")
        self.discord.stop()
        pygame.quit()

    @staticmethod
    def dump_status(status_text: str, score: int, state: str) -> None:
        """Write status.json (used by external tools / widgets)."""
        try:
            path = os.path.join(dependencies.get_device_dir(), "status.json")
            with open(path, "w", encoding="utf-8") as fh:
                json.dump({"status": status_text, "score": score, "state": state, "timestamp": time.time()}, fh)
        except OSError:
            pass

    # ------------------------------------------------------------------
    # Top level
    # ------------------------------------------------------------------
    async def run(self) -> None:
        await self.boot()
        try:
            await self._main_loop()
        finally:
            self.shutdown()

    async def _main_loop(self) -> None:
        while True:
            if self.pending_join:  # opened through an invite link: straight into that lobby
                res, self.pending_join = ("invite_join", self.pending_join), None
            else:
                res = await self.main_menu()
            if res == "exit":
                return
            setup = await self._setup_from_menu(res)
            if setup and await self.play(setup) == "exit":
                return

    @staticmethod
    def _new_seed() -> int:
        return int(time.time() * 1000) & (2**62 - 1)

    async def _setup_from_menu(self, res) -> Optional[RunSetup]:
        if res == "start":
            return RunSetup(settings.make_run_config(self._new_seed()))
        if res == "daily":
            day = sim.utc_today().isoformat()
            cfg = sim.RunConfig.standard(sim.daily_seed(day))
            return RunSetup(cfg, ghost=replays.best_for_day(day), day=day)
        if res == "oil":
            day = sim.utc_today().isoformat()
            return RunSetup(sim.RunConfig.standard(sim.daily_seed(day)), day=day, oil=True)
        if res == "multiplayer":
            if await menus.handle_multiplayer(self) == "start":
                return self._multiplayer_setup()
            return None
        if isinstance(res, tuple) and res[0] in ("discord_join", "invite_join"):
            if await menus.join_session(self, res[1]) == "start":
                return self._multiplayer_setup()
            return None
        if isinstance(res, tuple) and res[0] == "spectate":
            if await menus.watch_session(self, res[1]) == "start":
                return self._multiplayer_setup()
            return None
        if isinstance(res, tuple) and res[0] == "watch_live":
            return "exit" if await self.watch_live(res[1]) == "exit" else None
        if isinstance(res, tuple) and res[0] == "host_invite":
            if await menus.host_and_invite(self, res[1]) == "start":
                return self._multiplayer_setup()
            return None
        if isinstance(res, tuple) and res[0] in ("watch", "race"):
            data = res[1]
            cfg = replays.config_of(data)
            if res[0] == "watch":
                return RunSetup(cfg, replay=data)
            return RunSetup(cfg, ghost=data, day=data.get("day"))
        return None

    def _multiplayer_setup(self) -> RunSetup:
        client = self.mp_client
        seed = client.current_seed if client and client.current_seed is not None else self._new_seed()
        oil = bool(client and client.mode == "oil")
        late, height = client.take_late_join() if client else (False, None)
        watch = bool(client and client.spectator)
        if late and not watch and not oil:
            watch = True    # a round is running: watch it until somebody dies and the next one starts
        start = float(height or 0.0) if late and oil and not watch else 0.0
        return RunSetup(sim.RunConfig.standard(seed), multiplayer=True, oil=oil, spectate=watch, start_height=start)

    async def play(self, setup: RunSetup) -> str:
        """Run (and restart) games until the player returns to the menu or quits."""
        while True:
            if setup.oil:
                outcome = await oilmode.play(self, setup.cfg.seed, multiplayer=setup.multiplayer, day=setup.day,
                                             start_height=setup.start_height, spectate=setup.spectate)
            else:
                outcome = await self.run_once(setup)
            if outcome == "restart":
                setup = self._next_setup(setup)
                continue
            if outcome == "menu":
                kicked = bool(self.mp_client and self.mp_client.was_kicked)
                self.leave_multiplayer()
                if kicked:
                    await menus.message(t("mp.title"), [t("mp.kicked")], error=True)
            return outcome

    def _next_setup(self, setup: RunSetup) -> RunSetup:
        if setup.replay:
            return setup
        if setup.multiplayer:
            return self._multiplayer_setup()
        if setup.oil:
            return setup
        if setup.day:
            return RunSetup(setup.cfg, ghost=replays.best_for_day(setup.day), day=setup.day)
        if setup.ghost:
            return RunSetup(setup.cfg, ghost=setup.ghost, day=setup.day)
        return RunSetup(settings.make_run_config(self._new_seed()))

    # ------------------------------------------------------------------
    # Menus
    # ------------------------------------------------------------------
    async def main_menu(self):
        self.stop_publishing()
        while True:
            res = await self._main_menu_once()
            if res != "reload":
                return res

    async def _main_menu_once(self):
        self.discord.update(t("presence.menu"), t("presence.ready"))
        self.dump_status("Menu", 0, "menu")

        def background(surface, dt):
            size = surface.get_size()
            if self.menu_bg is None or (self.menu_bg.w, self.menu_bg.h) != size:
                self.menu_bg = fx.AmbientBackground(self.potato, *size)
            self.menu_bg.update(dt)
            self.menu_bg.draw(surface)

        def poll_discord():
            join = self.discord.take_join_request()
            if join:
                return ("discord_join", join)
            return "update" if updates.pending() else None  # the launch check found a newer release

        async def settings_action():
            await options.start()
            self.apply_settings()
            return "reload"

        async def open_scores():
            await scores.start()

        async def open_achievements():
            await achievements.show_achievements_gui()

        async def open_replays():
            picked = await replays.start()
            return picked if picked else None

        hub = self.social
        hub.own_png = self.potato_png

        async def open_play():
            return await menus.play_menu(self, background)

        if self.menu_scene is None:  # kept between visits so the potatoes don't all drop in again
            self.menu_scene = social.PotatoSky(hub, self.potato, self.default_potato)
        self.menu_scene.own, self.menu_scene.default = self.potato, self.default_potato  # skin may have changed
        buttons = [
            menus.button(t("menu.play"), pygame_ui.BTN_GREEN, open_play),
            menus.button(t("menu.multiplayer"), pygame_ui.BTN_PURPLE, lambda: "multiplayer"),
            menus.button(t("menu.scores"), pygame_ui.BTN_BLUE, open_scores),
            menus.button(t("menu.replays"), pygame_ui.BTN_ORANGE, open_replays),
            menus.button(t("menu.achievements"), ((255, 215, 0), (218, 165, 32)), open_achievements),
            menus.button(t("menu.settings"), pygame_ui.BTN_PURPLE, settings_action),
        ]
        if not web.IS_WEB:
            buttons.append(menus.button(t("menu.quit"), pygame_ui.BTN_RED, lambda: "exit"))
        if web.IS_WEB and not web.is_app():
            buttons.append(menus.button(t("menu.get_app"), pygame_ui.BTN_GREEN, menus.get_desktop_app))
        _, right = menus.main_menu_footer(self)

        def leave():
            if not web.IS_WEB:
                return "exit"
            if web.is_app():  # Android's Back button on the main menu
                web.app_minimize()
            return None  # a web page can't close itself: quitting would only freeze it

        res = await menus.run_overlay(
            GAME_NAME, [], buttons, background=background, dim=30, wave_title=True,
            on_esc=leave, on_enter=open_play, per_frame=poll_discord,
            footer_left=lambda: menus.main_menu_footer(self)[0], footer_right=right,
            footer_center=lambda: self.server_warning, scene=self.menu_scene, hud=hub, panel=False,
        )
        if res == "update":
            release = updates.take_offer()
            if release:
                await updates.prompt(release)
            return "reload"
        if res == "sign_in":
            await menus.ensure_signed_in(self)
            return "reload"
        if res == "players":
            return await menus.show_online_players(self) or "reload"
        if res == "notifications":
            return await menus.show_notifications(self) or "reload"
        return res

    # ------------------------------------------------------------------
    # Records / leaderboard helpers
    # ------------------------------------------------------------------
    def _wr_key(self, cfg: sim.RunConfig, day: Optional[str]) -> tuple:
        return (cfg.game_mode, cfg.difficulty, day)

    def _prefetch_world_record(self, cfg: sim.RunConfig, day: Optional[str]) -> None:
        key = self._wr_key(cfg, day)
        cached = self.wr_cache.get(key)
        if cached and time.time() - cached[0] < WR_REFRESH_SECONDS:
            return
        self.wr_cache[key] = (time.time(), cached[1] if cached else None)

        def work():
            self.wr_cache[key] = (time.time(), scores.get_world_record(cfg.game_mode, cfg.difficulty, day))

        async def work_web():
            status, data = await friends_client.request_async(
                "GET", "/leaderboard",
                params={"mode": cfg.game_mode, "difficulty": cfg.difficulty, "day": day, "limit": 1})
            board = data if status == 200 and isinstance(data, list) else None
            self.wr_cache[key] = (time.time(), int(board[0]["score"]) if board else None)

        web.spawn(work_web if web.IS_WEB else work)

    def _world_record(self, cfg: sim.RunConfig, day: Optional[str]) -> Optional[int]:
        cached = self.wr_cache.get(self._wr_key(cfg, day))
        return cached[1] if cached else None

    def _check_server_version(self) -> None:
        """Compare the server's rules fingerprint with ours; warn loudly instead of failing silently later."""
        theirs = scores.server_sim_version()
        ours = sim.sim_version(self.powerup_types)
        if theirs is not None and theirs != ours:
            print(f"[Server] RULES MISMATCH: game {ours} vs server {theirs}. Online scores will be rejected "
                  "until both run the same code (git pull on the server, restart it).")
            self.server_warning = t("menu.server_mismatch")
        else:
            self.server_warning = ""

    def _submit_async(self, cfg: sim.RunConfig, inputs: list[int], day: Optional[str], points: int) -> None:
        self.submit_text = t("lose.submitting")

        async def work_web():
            done(await scores.submit_run_web(self.name, cfg, inputs, day, self.powerup_types))

        def work():
            done(scores.submit_run(self.name, cfg, inputs, day, self.powerup_types))

        def done(result):
            error = result.get("error")
            if error:
                self.submit_text = t({
                    "offline": "lose.err_offline", "version": "lose.err_version", "auth": "lose.err_auth",
                    "rate": "lose.err_rate",
                }.get(error, "lose.err_rejected"))
                if error == "version":
                    self.server_warning = t("menu.server_mismatch")
            elif result.get("score") != points:  # the server replayed our inputs and got a different answer
                self.submit_text = t("lose.score_mismatch", server=result.get("score"), local=points)
            elif result.get("world_record"):
                self.submit_text = t("lose.rank_wr")
            elif result.get("rank"):
                self.submit_text = t("lose.rank", rank=result["rank"])
            else:
                self.submit_text = ""
            self.wr_cache.pop(self._wr_key(cfg, day), None)

        web.spawn(work_web if web.IS_WEB else work)

    # ------------------------------------------------------------------
    # Pause / countdown / end-of-run screens
    # ------------------------------------------------------------------
    async def _pause_menu(self) -> str:
        async def on_scores():
            await scores.start()

        async def on_settings():
            await options.start()
            self.apply_settings()

        buttons = [menus.button(t("pause.resume"), pygame_ui.BTN_GREEN, lambda: "resume")]
        buttons += [
            menus.button(t("menu.scores"), pygame_ui.BTN_BLUE, on_scores),
            menus.button(t("menu.settings"), pygame_ui.BTN_PURPLE, on_settings),
        ]
        buttons += [
            menus.button(t("pause.main_menu"), pygame_ui.BTN_BLUE, lambda: "menu"),
        ]
        if not web.IS_WEB:
            buttons.append(menus.button(t("menu.quit"), pygame_ui.BTN_RED, lambda: "exit"))
        return await menus.run_overlay(t("pause.title"), [], buttons, on_esc=lambda: "resume", on_enter=lambda: "resume")

    async def _countdown(self, frozen: pygame.Surface) -> bool:
        """3-2-1 before resuming. Returns False if the window was closed."""
        for number in (3, 2, 1):
            start = time.perf_counter()
            while (elapsed := time.perf_counter() - start) < 0.75:
                for event in display.events():
                    if event.type == pygame.QUIT:
                        return False
                cv = display.canvas()
                cv.blit(frozen, (0, 0))
                pygame_ui.dim_overlay(cv, 90)
                scale = 1.6 - 0.6 * fx.ease_out_cubic(elapsed / 0.4)
                surf = pygame_ui.font(120).render(str(number), True, (255, 255, 255))
                surf = gfx.smoothscale(surf, (int(surf.get_width() * scale), int(surf.get_height() * scale)))
                surf.set_alpha(int(255 * (1 - fx.clamp01((elapsed - 0.5) / 0.25))))
                pygame_ui.blit_center(cv, surf, cv.get_rect().center)
                display.present()
                self.clock.tick(display.FPS)
                await asyncio.sleep(0)  # let the browser draw and deliver input
        return True

    def _mp_died(self, run: sim.Run) -> None:
        """Bookkeeping when you die in multiplayer (the lobby keeps going; you spectate instead of a lose screen)."""
        self.dump_status("Game over", run.points, "dead")
        self.discord.update(t("presence.over"))
        self.achievements.update_stat("high_score", run.points, incremental=False)

    async def _lose_screen(self, setup: RunSetup, run: sim.Run, record_label: str, replay_data: dict) -> str:
        saved = [False]
        extra_lines = self.achievements.pop_unlocked()

        def on_save():
            replays.save(replay_data)
            saved[0] = True

        async def on_leaderboard():
            await scores.start_public(run.cfg.game_mode, run.cfg.difficulty, setup.day)

        buttons = [
            menus.button(t("lose.restart"), pygame_ui.BTN_GREEN, lambda: "restart"),
            menus.button(t("pause.main_menu"), pygame_ui.BTN_BLUE, lambda: "menu"),
            menus.button(t("lose.leaderboard"), pygame_ui.BTN_BLUE, on_leaderboard),
            menus.button(t("lose.save_replay"), pygame_ui.BTN_PURPLE, on_save),
        ]
        if not web.IS_WEB:
            buttons.append(menus.button(t("menu.quit"), pygame_ui.BTN_RED, lambda: "exit"))

        def info():
            lines = [t("lose.score", points=run.points)]
            if record_label:
                lines.append(record_label)
            if saved[0]:
                lines.append(t("lose.saved"))
            elif self.submit_text:
                lines.append(self.submit_text)
            lines += [t("lose.achievement", title=title) for title in extra_lines[:2]]
            return lines

        return await menus.run_overlay(
            t("lose.title"), info, buttons, title_color=(255, 80, 80), on_esc=lambda: "menu",
            on_enter=lambda: "restart",
        )

    # ------------------------------------------------------------------
    # The game loop
    # ------------------------------------------------------------------
    async def run_once(self, setup: RunSetup) -> str:
        s = settings.load()
        cfg = setup.cfg
        run = sim.Run(cfg, self.powerup_types)
        replay = setup.replay
        mp = setup.multiplayer

        replay_jumps = set(replay["inputs"]) if replay else set()
        replay_total = int(replay.get("steps", 0)) if replay else 0
        replay_markers = sorted(replay_jumps)
        replay_paused, replay_speed = False, 1.0

        ghost = ghost_jumps = None
        if setup.ghost:
            ghost = sim.Run(replays.config_of(setup.ghost), self.powerup_types)
            ghost_jumps = set(setup.ghost["inputs"])

        publisher = None
        if not replay and not mp:
            publisher = self.publish({"mode": "classic", "seed": cfg.seed, "config": cfg.to_dict(),
                                      "version": sim.sim_version(self.powerup_types)})
        pipe_color = sim.pipe_color(cfg.seed)
        fx_particles = particles.ParticleManager()
        fx_power = powerfx.PowerupFX()
        started_at = time.perf_counter()
        texts: list[render.FloatingText] = []
        inputs: list[int] = []
        personal_best = 0 if (replay or mp) else records.best(cfg.game_mode, cfg.difficulty, setup.day)
        if not replay and not mp:
            self._prefetch_world_record(cfg, setup.day)
            self.achievements.update_stat("total_games", 1)
        self.submit_text = ""

        tumble: Optional[deathfx.DeathTumble] = None
        celebration: Optional[fx.RecordCelebration] = None
        record_kind: Optional[str] = None
        watch_only = mp and setup.spectate   # a watcher, or somebody who arrived while a round was running
        dying = watch_only
        spectating = watch_only     # multiplayer: after the death animation you watch the others
        spec_run: Optional[sim.Run] = sim.Run(cfg, self.powerup_types) if watch_only else None
        spec_target: Optional[str] = None
        spec_hits = mpview.Hits()
        acc = 0.0
        jump_latch = False
        run_started = time.perf_counter()
        mode_label = f"{t('mode.' + cfg.game_mode)} | {t('difficulty.' + cfg.difficulty)}"
        if setup.day:
            mode_label = f"{t('menu.daily')} {setup.day}"
        jump_hint = t("hud.hint_jump", key=s["key_jump"].upper())

        presence = (t("presence.replay") if replay else t("presence.mp_play") if mp
                    else t("presence.playing", mode=t("mode." + cfg.game_mode)))
        self.discord.update(presence)
        self.dump_status("Playing", 0, "playing")
        self.clock.tick()

        def best_banner() -> str:
            if replay or mp:
                return ""
            wr = self._world_record(cfg, setup.day)
            text = t("hud.best", pb=personal_best)
            return text + (f"  |  {t('hud.wr', wr=wr)}" if wr is not None else "")

        def draw_scene(view: render.View) -> None:
            canvas = display.canvas()
            oy = display.field_offset(canvas.get_height())
            view.oy = oy
            render.draw_world(canvas, view)
            if tumble:
                img = self.sprites.get(tumble.angle)
                cx, cy = tumble.center
                canvas.blit(img, img.get_rect(center=(cx, cy + oy)))
            if celebration:
                celebration.width = canvas.get_width()
                celebration.oy = oy
                celebration.draw(canvas)

        def remote_players(followed: Optional[str] = None) -> list:
            """Everyone else who is in the round, each with their own potato, at their place in the world."""
            client = self.mp_client
            out = []
            for pid, p in list(client.remote_players.items()):
                if p["alive"] and p["in_round"]:
                    out.append(render.RemotePlayer(
                        p["name"], p["curr_dist"], p["curr_y"], p["curr_rot"],
                        sprites=self.remote_skins.sprites(pid, client.skins.get(pid)), highlight=pid == followed))
            return out

        def alive_others() -> list[str]:
            return [r["id"] for r in self.mp_client.roster() if not r["is_you"] and r["alive"] and r["in_round"]]

        def toggle_ready() -> None:
            me = next((r for r in self.mp_client.roster() if r["is_you"]), {})
            self.mp_client.send_ready(not me.get("ready", False))

        def cycle_target(step: int) -> None:
            nonlocal spec_target
            ids = alive_others()
            if ids:
                spec_target = ids[((ids.index(spec_target) if spec_target in ids else -1) + step) % len(ids)]

        def spectator_event(event) -> Optional[str]:
            """Keys and clicks while you are dead in multiplayer; returns ``"menu"`` to leave."""
            nonlocal spec_target
            client = self.mp_client
            if not client:
                return None
            if event.type == pygame.KEYDOWN:
                if event.key == pygame.K_ESCAPE:
                    return "menu"
                if event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                    toggle_ready()
                elif event.key in (pygame.K_LEFT, pygame.K_a):
                    cycle_target(-1)
                elif event.key in (pygame.K_RIGHT, pygame.K_d):
                    cycle_target(1)
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                for key, rect in spec_hits.buttons.items():
                    if rect.collidepoint(event.pos):
                        if key == "ready":
                            toggle_ready()
                        elif key == "start":
                            client.admin_start()
                        elif key == "leave":
                            return "menu"
                        return None
                if client.is_admin:
                    for pid, rect in spec_hits.kick.items():
                        if rect.collidepoint(event.pos):
                            client.admin_kick(pid)
                            return None
                for pid, rect in spec_hits.rows.items():
                    if rect.collidepoint(event.pos):
                        spec_target = pid
                        return None
            return None

        def draw_spectator() -> None:
            """The world from an alive player's point of view, with the list and a small menu in the corners."""
            nonlocal spec_target, spec_hits
            client = self.mp_client
            roster = client.roster()
            ids = alive_others()
            if spec_target not in ids:  # the followed player died (or left): move on, or freeze if nobody is left
                spec_target = ids[0] if ids else None
            target = client.remote_players.get(spec_target) if spec_target else None
            if target:  # same seed => same pipes; only the scroll position and height come from the followed player
                spec_run.scroll = spec_run.prev_scroll = -target["curr_dist"]
                spec_run.y = spec_run.prev_y = target["curr_y"]
                spec_run.pipes_passed, spec_run.bonus_points = int(target["score"]), 0
            draw_scene(render.View(
                run=spec_run, alpha=1.0, sprites=self.sprites, pipe_color=pipe_color,
                mode_label=t("mp.spectating", name=target["name"]) if target
                else t("mp.waiting_round" if client.spectator else "mp.nobody_alive"),
                remotes=remote_players(spec_target), hide_potato=True, time=time.perf_counter() - started_at))
            canvas = display.canvas()
            oy = display.field_offset(canvas.get_height())
            mouse = display.mouse_pos()
            me = next((r for r in roster if r["is_you"]), {})
            status = [] if client.spectator else [t("lose.score", points=run.points)]
            if len(ids) > 1:
                status.append(t("mp.switch_hint"))
            hits = mpview.Hits()
            mpview.draw_player_list(canvas, roster, oy, mouse=mouse, can_kick=client.is_admin, selectable=True,
                                    followed_id=spec_target, hits=hits)
            mpview.draw_spectator_panel(canvas, oy, status=status, my_ready=bool(me.get("ready")),
                                        is_host=client.is_admin, mouse=mouse, hits=hits, watcher=client.spectator)
            spec_hits = hits

        def build_view(alpha: float) -> render.View:
            remotes = []
            if mp and self.mp_client:
                remotes = remote_players()
            info = None
            if replay:
                info = {"paused": replay_paused, "speed": replay_speed, "frame": run.steps,
                        "total": replay_total, "markers": replay_markers}
            show_hint = not replay and time.perf_counter() - run_started < 3.0 and run.steps < 180
            return render.View(
                run=run, alpha=alpha, sprites=self.sprites, pipe_color=pipe_color, mode_label=mode_label,
                particles=fx_particles, texts=texts, ghost=ghost, ghost_label=t("ghost.label"), remotes=remotes,
                self_label=t("mp.you") if mp else "", hide_potato=dying, replay_info=info, hint=jump_hint if show_hint else "",
                record_banner=best_banner(), powerfx=fx_power, time=time.perf_counter() - started_at,
            )

        def touch_buttons() -> dict[str, pygame.Rect]:
            """Phones have no Esc/P keys: buttons in the bottom-right corner (browser only)."""
            canvas = display.canvas()
            x = canvas.get_width() - 62
            y = min(canvas.get_height(), display.field_offset(canvas.get_height()) + sim.HEIGHT) - 112
            names = ["pause", "play", "speed"] if replay else ["pause"]
            return {name: pygame.Rect(x - 60 * i, y, 52, 48) for i, name in enumerate(names)}

        def draw_touch_buttons() -> None:
            canvas = display.canvas()
            for name, rect in touch_buttons().items():
                pygame_ui.draw_rounded_rect(canvas, (30, 30, 45), rect, radius=10, border=2,
                                            border_color=(200, 200, 230))
                cx, cy = rect.center
                white = (255, 255, 255)
                if name == "speed":
                    pygame_ui.blit_center(canvas, pygame_ui.font(18).render(f"{replay_speed:g}x", True, white), (cx, cy))
                elif name == "play" and replay_paused:
                    gfx.polygon(canvas, white, [(cx - 7, cy - 11), (cx - 7, cy + 11), (cx + 11, cy)])
                elif name == "play":
                    gfx.rect(canvas, white, (cx - 9, cy - 9, 18, 18))
                else:  # pause
                    gfx.rect(canvas, white, (cx - 9, cy - 11, 6, 22))
                    gfx.rect(canvas, white, (cx + 3, cy - 11, 6, 22))

        def fast_forward(target: int) -> None:
            nonlocal run, acc
            run = sim.Run(cfg, self.powerup_types)
            for i in range(min(target, replay_total)):
                if run.dead:
                    break
                run.step(i in replay_jumps)
            texts.clear()
            fx_particles.particles.clear()
            fx_power.reset()
            acc = 0.0

        def begin_death() -> None:
            nonlocal dying, tumble, celebration, record_kind
            dying = True
            center = run.center
            if not (replay or mp):
                record_kind = fx.pick_record_kind(run.points, personal_best, self._world_record(cfg, setup.day))
            if record_kind:
                wr_hit = record_kind == fx.WORLD_RECORD
                celebration = fx.RecordCelebration(
                    record_kind, center, self.potato,
                    label=t("record.wr" if wr_hit else "record.pb"),
                    sublabel=t("record.score", points=run.points),
                    on_burst=lambda: self.play_sound("score"),
                )
            else:
                tumble = deathfx.DeathTumble(run, (sim.SPRITE_W, sim.SPRITE_H), center, run.angle)
            self.play_sound("death")
            fx_particles.create_collision_effect(center[0], center[1])

        def handle_events(ev: sim.StepEvents) -> None:
            if ev.jumped:
                self.play_sound("jump")
                fx_particles.create_jump_effect(sim.PLAYER_X + 39, run.y + 58)
            if ev.scored:
                self.play_sound("score")
            for pickup in ev.pickups:
                self.play_sound("powerup")
                kind = pickup["type"]
                if kind == "score":
                    text, color = f"+{pickup['value']}", (255, 215, 0)
                elif kind == "invincibility":
                    text, color = t("effect.shield"), (0, 255, 255)
                elif pickup["value"] and pickup["value"] > 1:
                    text, color = t("effect.speed_up"), (255, 50, 50)
                else:
                    text, color = t("effect.slow_mo"), (100, 100, 255)
                px, py = run.center
                texts.append(render.FloatingText(text, px, py - 40, color))
                fx_power.on_pickup(pickup)
                if not replay:
                    self.achievements.update_stat("total_powerups", 1)
                    self.achievements.update_stat("powerups_in_run", run.pickups_collected, incremental=False)
            for gone in ev.expired:
                fx_power.on_expire(gone, run.center)
            if ev.died and not dying:
                begin_death()

        while True:
            dt = min(self.clock.tick(0 if web.IS_WEB else s["max_fps"]) / 1000, 0.1)
            await asyncio.sleep(0)  # let the browser draw and deliver input
            pause_requested = False

            for event in display.events():
                if event.type == pygame.QUIT:
                    return "exit"
                if spectating:
                    outcome = spectator_event(event)
                    if outcome:
                        return outcome
                if replay and event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                    cv = display.canvas()
                    bar_y = sim.HEIGHT - 50 + display.field_offset(cv.get_height())
                    if bar_y - 6 <= event.pos[1] <= bar_y + 16 and 20 <= event.pos[0] <= cv.get_width() - 20:
                        fast_forward(int((event.pos[0] - 20) / (cv.get_width() - 40) * replay_total))
                    continue
                if replay and event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_p:
                        replay_paused = not replay_paused
                    elif event.key in (pygame.K_PLUS, pygame.K_EQUALS, pygame.K_KP_PLUS):
                        replay_speed = min(4.0, replay_speed + 0.5)
                    elif event.key in (pygame.K_MINUS, pygame.K_KP_MINUS):
                        replay_speed = max(0.5, replay_speed - 0.5)
                    elif event.key == pygame.K_r:
                        fast_forward(0)
                if web.IS_WEB and event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and not dying:
                    tapped = next((k for k, r in touch_buttons().items() if r.collidepoint(event.pos)), None)
                    if tapped == "pause":
                        pause_requested = True
                    elif tapped == "play":
                        replay_paused = not replay_paused
                    elif tapped == "speed":
                        replay_speed = 0.5 if replay_speed >= 4.0 else replay_speed + 0.5
                    if tapped:
                        continue  # a tap on a button is not a jump
                action = self.controls.classify(event)
                if action == controls.FULLSCREEN:
                    self.toggle_fullscreen()
                elif action == controls.PAUSE and not dying:
                    pause_requested = True
                elif action == controls.FOCUS_LOST and s["auto_pause"] and not dying:
                    pause_requested = True
                elif action == controls.JUMP and not replay and not dying:
                    jump_latch = True

            if pause_requested:
                build = build_view(1.0)
                draw_scene(build)
                frozen = display.canvas().copy()
                self.discord.update(t("presence.paused"))
                self.dump_status("Paused", run.points, "paused")
                choice = await self._pause_menu()
                if choice in ("exit", "menu"):
                    return choice
                if not await self._countdown(frozen):
                    return "exit"
                self.discord.update(presence)
                self.dump_status("Playing", run.points, "playing")
                self.clock.tick()
                acc, jump_latch = 0.0, False
                continue

            if mp and self.mp_client:
                if self.mp_client.should_start_game:
                    self.mp_client.should_start_game = False
                    return "restart"
                if self.mp_client.connection_error or self.mp_client.was_kicked:
                    return "menu"
                spin = (pygame.time.get_ticks() // 5) % 360 if dying else run.angle
                self.mp_client.update_interpolation(1 - math.exp(-dt * 20))
                self.remote_skins.forget_missing(set(self.mp_client.remote_players))
                self.mp_client.send_update(sim.PLAYER_X, run.y, spin, not dying, run.points, dist=-run.scroll)

            if not dying:
                if replay:
                    acc += 0 if replay_paused else dt * replay_speed
                else:
                    acc += dt
                while acc >= sim.STEP and not run.dead:
                    acc -= sim.STEP
                    if replay:
                        if run.steps >= replay_total:
                            run.force_end("end")
                            begin_death()
                            break
                        jump = run.steps in replay_jumps
                    else:
                        jump = jump_latch
                        jump_latch = False
                        if jump:
                            inputs.append(run.steps)
                    if publisher:
                        publisher.step(run.steps, jump)
                    handle_events(run.step(jump))
                    fx_power.on_step(run)
                    if ghost is not None and not ghost.dead:
                        ghost.step(ghost.steps in ghost_jumps)
                if publisher:
                    publisher.flush()
                if run.dead and not dying:
                    begin_death()
                if publisher and run.dead:
                    publisher.end()
            else:
                if tumble:
                    tumble.update(dt)
                if celebration:
                    celebration.update(dt)

            fx_particles.update(dt)
            fx_power.update(dt, run)
            texts[:] = [ft for ft in texts if ft.update(dt)]

            if spectating:
                draw_spectator()
            else:
                alpha = 1.0 if (dying or (replay and replay_paused)) else min(1.0, acc / sim.STEP)
                draw_scene(build_view(alpha))
                if mp and self.mp_client:
                    cv = display.canvas()
                    mpview.draw_player_list(cv, self.mp_client.roster(), display.field_offset(cv.get_height()))
                if web.IS_WEB and not dying:
                    draw_touch_buttons()
            display.present()

            finished = (tumble and tumble.finished) or (celebration and celebration.finished)
            if dying and finished and not spectating:
                if mp and self.mp_client:
                    spectating = True
                    tumble = celebration = None
                    spec_run = sim.Run(cfg, self.powerup_types)
                    spec_run.scroll = spec_run.prev_scroll = run.scroll  # start where you died, then follow someone
                    spec_run.y = spec_run.prev_y = run.y
                    self._mp_died(run)
                else:
                    return await self._finish_run(setup, run, inputs, record_kind)

    def publish(self, run: dict) -> Optional[live.Publisher]:
        """Announce a solo run so that others can watch it (signed-in players only; never blocks)."""
        token = friends_client.auth_token()
        if not token:
            return None
        if self.live_publisher is None or self.live_publisher.closed:
            self.live_publisher = live.Publisher(token)
        self.live_publisher.start(run)
        return self.live_publisher

    def stop_publishing(self) -> None:
        if self.live_publisher is not None:
            self.live_publisher.close()
            self.live_publisher = None

    async def watch_live(self, name: str) -> Optional[str]:
        """Watch ``name``'s solo games until we (or they) leave. Returns ``"exit"`` to quit the game."""
        token = friends_client.auth_token()
        if not token:
            return None
        viewer = live.Viewer(name, token)
        skin = self.social.skin_raw.get(name)
        sprites = self.remote_skins.sprites(f"live:{name}", skin[1] if skin else None)
        self.discord.update(t("presence.replay"))
        try:
            while True:
                viewer.poll()
                if viewer.run and viewer.run.get("mode") == "oil" and not viewer.gone:
                    outcome = await oilmode.play(self, viewer.run["seed"], live=viewer, sprites=sprites)
                else:
                    outcome = await watch.classic(self, viewer, sprites)
                if outcome != "switch":
                    return "exit" if outcome == "exit" else None
        finally:
            viewer.close()

    async def _finish_run(self, setup: RunSetup, run: sim.Run, inputs: list[int], record_kind: Optional[str]) -> str:
        """After the death animation: store the score, submit it and show the end screen."""
        cfg = setup.cfg
        if setup.replay:
            return await menus.run_overlay(
                t("replay.finished"), [], [
                    menus.button(t("replay.again"), pygame_ui.BTN_GREEN, lambda: "restart"),
                    menus.button(t("pause.main_menu"), pygame_ui.BTN_BLUE, lambda: "menu"),
                    menus.button(t("menu.quit"), pygame_ui.BTN_RED, lambda: "exit"),
                ], on_esc=lambda: "menu", on_enter=lambda: "restart")

        self.dump_status("Game over", run.points, "dead")
        self.discord.update(t("presence.over"))
        self.achievements.update_stat("high_score", run.points, incremental=False)

        replay_data = replays.build(cfg, inputs, run.steps, run.points, self.name, setup.day)
        if not setup.multiplayer:
            records.add(run.points, self.name, cfg.game_mode, cfg.difficulty, setup.day)
            if setup.day:
                replays.save_best_for_day(replay_data, setup.day)
            if run.points > 0:
                self._submit_async(cfg, inputs, setup.day, run.points)

        label = ""
        if record_kind == fx.WORLD_RECORD:
            label = t("record.wr")
        elif record_kind == fx.PERSONAL_BEST:
            label = t("record.pb")
        return await self._lose_screen(setup, run, label, replay_data)


async def main() -> None:
    await App().run()
