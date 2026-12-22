"""Rising Oil: the game loop, drawing and input (the rules are in ``game/oil.py``)."""

from __future__ import annotations

import asyncio
import math

import pygame

from game import controls, display, gfx, menus, mpview, oil, oilfx, pygame_ui, records, settings, sim, watch
from game.i18n import t
from shared import web
from shared.live import Pacer

COLORS = {"normal": (196, 168, 120), "crumble": (150, 105, 80), "butter": (255, 224, 90),
          "bouncy": (100, 210, 130), "moving": (120, 170, 235)}
PICKUPS = {"rocket": ((255, 110, 60), "^"), "shield": ((80, 220, 255), "O"), "sabotage": ((200, 90, 230), "!")}
INK_SECONDS = 3.0
DEATH_SPLASH = 1.3   # seconds of splash and sizzle before the solo "Fried!" screen


def _text(surface, text, size, color, center):
    pygame_ui.blit_center(surface, pygame_ui.font(size).render(text, True, color), center)


def _buttons(canvas) -> dict[str, pygame.Rect]:
    w, h = canvas.get_size()
    size = 92
    y = h - size - 14
    return {"left": pygame.Rect(14, y, size, size), "right": pygame.Rect(26 + size, y, size, size),
            "jump": pygame.Rect(w - size - 14, y, size, size)}


async def play(app, seed: int, *, multiplayer: bool = False, day=None, start_height: float = 0.0,
               spectate: bool = False,
               live=None, sprites=None) -> str:
    """One round. Returns ``"restart"``, ``"menu"`` or ``"exit"``.

    ``live``: watch somebody's solo climb (a :class:`shared.live.Viewer`), drawn with their ``sprites``.
    ``start_height``: arrive in a round that is already running (multiplayer). ``spectate``: only watch it.
    """
    client = app.mp_client if multiplayer else None
    climb = oil.Climb(seed, start_height if client else 0.0)
    if client and spectate:
        climb.dead = True   # watching: same screen as after dying, minus the potato
    pacer = Pacer()
    number = live.number if live else 0
    live_move = 0
    publisher = None
    if live:
        sprites = sprites or app.sprites
    s = settings.load()
    fingers: dict[int, tuple[int, int]] = {}
    touch = web.IS_WEB
    acc = ink = notice_time = leave_armed = 0.0
    notice, jump_latch, over, follow = "", False, "", None
    hits = mpview.Hits()
    best = records.best("RisingOil", "Normal", day)
    effects = oilfx.OilFX()          # looks only: its own random numbers, nothing it does reaches the simulation
    rocketing = False
    dead_for = 0.0                   # solo: how long the splash plays before the "Fried!" screen
    if client:
        client.round_result = None
        client.attacks.clear()
    if not client and not live:
        publisher = app.publish({"mode": "oil", "seed": seed})
    app.discord.update(t("presence.mp_play") if client else t("presence.playing", mode=t("mode.RisingOil")))
    app.clock.tick()

    def say(text: str) -> None:
        nonlocal notice, notice_time
        notice, notice_time = text, 2.5

    def toggle_ready() -> None:
        me = next((r for r in client.roster() if r["is_you"]), {})
        client.send_ready(not me.get("ready", False))

    while True:
        dt = min(app.clock.tick(0 if web.IS_WEB else s["max_fps"]) / 1000, 0.1)
        await asyncio.sleep(0)
        watching = bool(client) and (climb.dead or bool(over))
        canvas = display.canvas()
        w_now, h_now = canvas.get_size()
        ox_now = (w_now - int(oil.WIDTH)) // 2   # where the fryer is while the potato climbs (the camera follows it)
        buttons = _buttons(canvas)
        paused = False

        for event in display.events():
            if event.type == pygame.QUIT:
                return "exit"
            if live:
                left_click = event.type == pygame.MOUSEBUTTONDOWN and event.button == 1
                action = app.controls.classify(event)
                if action == controls.PAUSE or (left_click and watch.leave_button().collidepoint(event.pos)):
                    return "menu"
                if action == controls.FULLSCREEN:
                    app.toggle_fullscreen()
                continue
            if event.type in (pygame.FINGERDOWN, pygame.FINGERMOTION):
                touch = True
                pos = display.finger_pos(event)
                fingers[event.finger_id] = pos
                if event.type == pygame.FINGERDOWN and buttons["jump"].collidepoint(pos):
                    jump_latch = True
                continue
            if event.type == pygame.FINGERUP:
                fingers.pop(event.finger_id, None)
                continue
            action = app.controls.classify(event)
            if action == controls.FULLSCREEN:
                app.toggle_fullscreen()
            elif action == controls.PAUSE:
                if not client:
                    paused = True
                elif client.spectator:
                    return "menu"
                elif leave_armed > 0:
                    return "menu"
                else:
                    leave_armed = 2.0
                    say(t("oil.leave_again"))
            elif action == controls.FOCUS_LOST and not client and s["auto_pause"]:
                paused = True
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                if watching:
                    for key, rect in hits.buttons.items():
                        if rect.collidepoint(event.pos):
                            if key == "ready":
                                toggle_ready()
                            elif key == "start":
                                client.admin_start()
                            else:
                                return "menu"
                    for pid, rect in hits.kick.items():
                        if client.is_admin and rect.collidepoint(event.pos):
                            client.admin_kick(pid)
                    for pid, rect in hits.rows.items():
                        if rect.collidepoint(event.pos):
                            follow = pid
                elif not fingers and not getattr(event, "touch", False) and buttons["jump"].collidepoint(event.pos):
                    jump_latch = True
            elif event.type == pygame.KEYDOWN and watching and event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                toggle_ready()
            elif action == controls.JUMP or (event.type == pygame.KEYDOWN and event.key in (pygame.K_UP, pygame.K_w)):
                jump_latch = True

        if paused:
            choice = await menus.run_overlay(t("mode.RisingOil"), [], [
                menus.button(t("oil.resume"), pygame_ui.BTN_GREEN, lambda: "resume"),
                menus.button(t("pause.main_menu"), pygame_ui.BTN_BLUE, lambda: "menu"),
            ], on_esc=lambda: "resume")
            if choice != "resume":
                return "exit" if choice == "exit" else "menu"
            fingers.clear()
            app.clock.tick()
            continue

        # steering: keyboard, gamepad, held on-screen buttons
        keys = pygame.key.get_pressed()
        held = list(fingers.values())
        if not fingers and pygame.mouse.get_pressed()[0]:
            held = [display.mouse_pos()]
        left = keys[pygame.K_LEFT] or keys[pygame.K_a] or any(buttons["left"].collidepoint(p) for p in held)
        right = keys[pygame.K_RIGHT] or keys[pygame.K_d] or any(buttons["right"].collidepoint(p) for p in held)
        move = int(bool(right)) - int(bool(left))
        for joy in app.controls.joysticks.values():
            axis = joy.get_axis(0) if joy.get_numaxes() else 0.0
            hat = joy.get_hat(0)[0] if joy.get_numhats() else 0
            if not move:
                move = hat or (1 if axis > 0.4 else -1 if axis < -0.4 else 0)

        if live:
            live.poll()
            if live.number != number:
                return "switch"   # the next run (of any mode)
            for _ in range(pacer.take(climb.steps, live.steps, dt, live.ended)):
                if climb.dead:
                    break
                live_move = live.move_at(climb.steps, live_move)
                ev = climb.step(live_move, climb.steps in live.jumps)
                if ev.died:
                    app.play_sound("death")
                    effects.death(ox_now + climb.x, h_now * 0.62 - (climb.oil - climb.y))

        others = {}
        if client:
            if client.should_start_game:
                client.should_start_game = False
                return "restart"
            if client.connection_error or client.was_kicked:
                return "menu"
            client.update_interpolation(1 - math.exp(-dt * 20))
            app.remote_skins.forget_missing(set(client.remote_players))
            others = {pid: p for pid, p in list(client.remote_players.items()) if p["in_round"] and p["alive"]}
            while client.attacks:
                kind = client.attacks.pop(0)
                if not climb.dead and not over:
                    climb.attacked(kind)
                    effects.attacked(kind, ox_now + climb.x, h_now * 0.62, h_now * 0.62 - (climb.oil - climb.y))
                    say(t(f"oil.hit_{kind}"))
                    if kind == "ink":
                        ink = INK_SECONDS
            if client.round_result and not over:
                winner = client.round_result["winner"]
                won = winner == client.client_id
                name = next((r["name"] for r in client.roster() if r["id"] == winner), "?")
                key = "oil.match_won" if client.round_result["match"] else "oil.round_won"
                over = t(key, name=t("mp.you") if won else name)

        if not climb.dead and not over and not live:
            acc += dt
            leader = max((p["curr_dist"] for p in others.values()), default=0.0)
            while acc >= oil.STEP and not climb.dead:
                acc -= oil.STEP
                was_grounded, fall, had_shield = climb.ground is not None, climb.vy, climb.shield
                if publisher:
                    publisher.step(climb.steps, jump_latch, move)
                ev = climb.step(move, jump_latch, leader)
                jump_latch = False
                feet = (ox_now + climb.x, h_now * 0.62)
                if ev.jumped:
                    app.play_sound("jump")
                    effects.jump(*feet)
                elif climb.ground is not None and not was_grounded and fall < -3:
                    effects.land(*feet, -fall)
                if ev.pickup:
                    app.play_sound("powerup")
                    say(t(f"oil.got_{ev.pickup}"))
                    effects.pickup(feet[0], feet[1] - 24, ev.pickup)
                    rocketing = ev.pickup == "rocket"
                if ev.attack and client:
                    client.send_sabotage(ev.attack)
                    effects.sabotage_sent(feet[0], feet[1] - 24)
                if had_shield and not climb.shield and not climb.dead:
                    effects.shield_saved(feet[0], h_now * 0.62 - (climb.oil - climb.y))
                if ev.died:
                    app.play_sound("death")
                    effects.death(feet[0], h_now * 0.62 - (climb.oil - climb.y))
                    if not client:
                        records.add(climb.score, app.name, "RisingOil", "Normal", day)
            if client:
                client.send_update(climb.x, 0, 0, not climb.dead, climb.score, dist=max(0.0, climb.y),
                                   force=climb.dead, oil=climb.oil)

        if publisher:
            publisher.flush()
            if climb.dead and dead_for == 0:
                publisher.end()
        if climb.dead:
            dead_for += dt
        if climb.dead and not client and not live and dead_for >= DEATH_SPLASH:
            choice = await menus.run_overlay(
                t("oil.fried"), [t("oil.height", m=climb.score), t("hud.best", pb=max(best, climb.score))], [
                    menus.button(t("replay.again"), pygame_ui.BTN_GREEN, lambda: "restart"),
                    menus.button(t("pause.main_menu"), pygame_ui.BTN_BLUE, lambda: "menu"),
                ], on_esc=lambda: "menu", on_enter=lambda: "restart")
            return choice if choice in ("restart", "menu") else "exit"

        notice_time = max(0.0, notice_time - dt)
        ink = max(0.0, ink - dt)
        leave_armed = max(0.0, leave_armed - dt)

        # --- drawing ---
        canvas = display.canvas()
        w, h = canvas.get_size()
        ox = (w - int(oil.WIDTH)) // 2
        cam_x, cam_y = climb.x, climb.y
        watched = None
        if client and (climb.dead or over) and others:
            if follow not in others:
                follow = max(others, key=lambda pid: others[pid]["curr_dist"])
            watched = others[follow]
            cam_y = watched["curr_dist"]

        def sy(y: float, h: int = h, cam_y: float = cam_y) -> int:
            return int(h * 0.62 - (y - cam_y))

        canvas.fill((28, 24, 34))
        gfx.rect(canvas, (52, 44, 58), (ox, 0, int(oil.WIDTH), h))
        effects.draw_walls(canvas, ox, oil.WIDTH, cam_y, h)

        climb.level.ensure(cam_y + h)
        for p in climb.level.platforms:
            py = sy(p.y)
            if py < -20 or py > h + 20 or not climb.solid(p):
                continue
            cx = ox + p.center(climb.steps) + (((climb.steps // 3) % 2) * 3 if p.index in climb.crumbling else 0)
            color = COLORS["butter"] if climb.grease else COLORS[p.kind]
            gfx.rect(canvas, color, (cx - p.w / 2, py, p.w, 14), border_radius=6)
            if p.pickup and p.index not in climb.taken:
                col, mark = PICKUPS[p.pickup]
                gfx.circle(canvas, col, (int(cx), py - 24), 14)
                _text(canvas, mark, 20, (255, 255, 255), (int(cx), py - 24))

        def potato(skin, x, y, label, canvas=canvas, ox=ox, sy=sy):
            image = skin.get(0)
            canvas.blit(image, image.get_rect(midbottom=(int(ox + x), sy(y) + 4)))
            _text(canvas, label, 16, (255, 255, 255), (int(ox + x), sy(y) - int(oil.BODY_H) - 16))

        for pid, p in others.items():
            potato(app.remote_skins.sprites(pid, client.skins.get(pid)), p["curr_x"], p["curr_dist"], p["name"])
        if not climb.dead:
            potato(sprites if live else app.sprites, cam_x, climb.y, live.name if live else t("mp.you") if client else "")
            if climb.shield:
                gfx.circle(canvas, (80, 220, 255), (int(ox + climb.x), sy(climb.y) - 24), 40, 3)

        # the oil of whoever the camera follows: every potato has its own
        level = climb.oil if watched is None else watched.get("curr_oil")   # None: an old server
        surface_y = None if level is None else sy(level)
        left, right = float(ox), float(ox + int(oil.WIDTH))
        feet_now = None if climb.dead or watched is not None else (ox + climb.x, float(sy(climb.y)))
        effects.update(dt, surface_y=surface_y, left=left, right=right, h=h, player=feet_now,
                       rocketing=rocketing and climb.vy > 6)
        if climb.vy <= 6:
            rocketing = False
        if surface_y is not None:
            effects.draw_oil(canvas, surface_y, left, right)
        effects.draw_particles(canvas, surface_y)
        if surface_y is not None:
            effects.draw_glow(canvas, surface_y, left, right)

        if ink > 0:
            layer = gfx.surface((w, h), pygame.SRCALPHA)
            for i in range(7):
                pos = (ox + (i * 233) % int(oil.WIDTH), 60 + (i * 179) % max(1, h - 160))
                gfx.circle(layer, (10, 5, 20, int(235 * min(1.0, ink))), pos, 60 + (i * 17) % 40)
            canvas.blit(layer, (0, 0))

        _text(canvas, t("oil.height", m=climb.score), 30, (255, 255, 255), (w // 2, 28))
        if not client and not live:
            _text(canvas, t("hud.best", pb=max(best, climb.score)), 18, (210, 210, 225), (w // 2, 56))
        if climb.steps < 240 and not climb.dead and not live:
            _text(canvas, t("oil.hint"), 18, (255, 230, 120), (w // 2, 90))
        if notice_time > 0:
            _text(canvas, notice, 26, (255, 230, 120), (w // 2, 130))
        if over:
            _text(canvas, over, 36, (255, 215, 80), (w // 2, h // 3))

        hits = mpview.Hits()
        if client:
            roster = client.roster()
            wins = "   ".join(f"{r['name']}: {r.get('wins', 0)}" for r in roster)
            _text(canvas, wins, 18, (210, 210, 225), (w // 2, 56))
            if climb.dead or over:
                mouse = display.mouse_pos()
                me = next((r for r in roster if r["is_you"]), {})
                oy = display.field_offset(h)
                mpview.draw_player_list(canvas, roster, oy, mouse=mouse, can_kick=client.is_admin, selectable=True,
                                        followed_id=follow, hits=hits)
                mpview.draw_spectator_panel(canvas, h - sim.HEIGHT,
                                            status=[] if client.spectator else [t("oil.height", m=climb.score)],
                                            my_ready=bool(me.get("ready")), is_host=client.is_admin,
                                            mouse=mouse, hits=hits, watcher=client.spectator)
        if live:
            _text(canvas, watch.status(live), 22, (255, 230, 120), (w // 2, 60))
            watch.draw_leave()
        if touch and not live and not climb.dead and not over:
            for name, rect in _buttons(canvas).items():
                pygame_ui.draw_rounded_rect(canvas, (30, 30, 45), rect, radius=18, border=2,
                                            border_color=(200, 200, 230))
                _text(canvas, {"left": "<", "right": ">", "jump": "^"}[name], 44, (255, 255, 255), rect.center)
        display.present()
