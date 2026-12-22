"""Watching somebody's solo game as it is played (Classic, Time Attack, Daily; Rising Oil is in ``oilmode``)."""

from __future__ import annotations

import asyncio
import time
from typing import Optional

import pygame

from game import controls, deathfx, display, particles, powerfx, pygame_ui, render, sim
from game.i18n import t
from shared import live, web


def status(viewer: live.Viewer) -> str:
    """The line at the top of the screen for whoever watches ``viewer``."""
    if viewer.gone:
        return t("live.gone", name=viewer.name)
    if viewer.run is None:
        return t("live.waiting", name=viewer.name)
    if viewer.ended:
        return t("live.over", name=viewer.name)
    return t("mp.spectating", name=viewer.name)


def leave_button() -> pygame.Rect:
    canvas = display.canvas()
    return pygame.Rect(12, canvas.get_height() - 52, 120, 40)


def draw_leave() -> None:
    rect = leave_button()
    pygame_ui.draw_button(display.canvas(), rect, t("common.back"), *pygame_ui.BTN_BLUE,
                          1.0 if rect.collidepoint(display.mouse_pos()) else 0.0, 18, (255, 255, 255))


async def classic(app, viewer: live.Viewer, sprites: render.SpriteCache) -> str:
    """Show ``viewer``'s run. Returns ``"menu"``, ``"exit"``, or ``"switch"`` when a Rising Oil run starts."""
    run: Optional[sim.Run] = None
    number = 0
    pacer = live.Pacer()
    cfg = None
    tumble: Optional[deathfx.DeathTumble] = None
    fx_particles = particles.ParticleManager()
    fx_power = powerfx.PowerupFX()
    started = time.perf_counter()
    app.clock.tick()

    while True:
        dt = min(app.clock.tick(0 if web.IS_WEB else 60) / 1000, 0.1)
        await asyncio.sleep(0)
        for event in display.events():
            if event.type == pygame.QUIT:
                return "exit"
            if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and leave_button().collidepoint(event.pos):
                return "menu"
            action = app.controls.classify(event)
            if action == controls.PAUSE:
                return "menu"
            if action == controls.FULLSCREEN:
                app.toggle_fullscreen()

        viewer.poll()
        if viewer.run and viewer.number != number:
            if viewer.run.get("mode") == "oil":
                return "switch"
            number = viewer.number
            cfg = sim.RunConfig.from_dict(viewer.run["config"], viewer.run["seed"])
            run, tumble = sim.Run(cfg, app.powerup_types), None
            pacer = live.Pacer()
            fx_particles.particles.clear()
            fx_power.reset()

        canvas = display.canvas()
        canvas.fill((28, 24, 34))
        outdated = bool(viewer.run) and viewer.run.get("version") != sim.sim_version(app.powerup_types)
        if run is None or cfg is None or outdated:
            text = t("live.version") if outdated else status(viewer)
            pygame_ui.blit_center(canvas, pygame_ui.font(26).render(text, True, (255, 255, 255)),
                                  (canvas.get_width() // 2, canvas.get_height() // 2))
        else:
            todo = pacer.take(run.steps, viewer.steps, dt, viewer.ended)
            quiet = todo > live.Pacer.LAG   # catching up: no effects or sounds for what already happened
            for _ in range(todo):
                if run.dead:
                    break
                ev = run.step(run.steps in viewer.jumps)
                fx_power.on_step(run)
                if quiet:
                    continue
                if ev.jumped:
                    app.play_sound("jump")
                    fx_particles.create_jump_effect(sim.PLAYER_X + 39, run.y + 58)
                if ev.scored:
                    app.play_sound("score")
                for pickup in ev.pickups:
                    app.play_sound("powerup")
                    fx_power.on_pickup(pickup)
                for gone in ev.expired:
                    fx_power.on_expire(gone, run.center)
            if run.dead and tumble is None:
                tumble = deathfx.DeathTumble(run, (sim.SPRITE_W, sim.SPRITE_H), run.center, run.angle)
                fx_particles.create_collision_effect(*run.center)
                app.play_sound("death")
            if tumble:
                tumble.update(dt)
            fx_particles.update(dt)
            fx_power.update(dt, run)
            oy = display.field_offset(canvas.get_height())
            view = render.View(run=run, alpha=1.0, sprites=sprites, pipe_color=sim.pipe_color(cfg.seed),
                               mode_label=status(viewer), particles=fx_particles, powerfx=fx_power,
                               hide_potato=tumble is not None, time=time.perf_counter() - started)
            view.oy = oy
            render.draw_world(canvas, view)
            if tumble:
                image = sprites.get(tumble.angle)
                cx, cy = tumble.center
                canvas.blit(image, image.get_rect(center=(cx, cy + oy)))
        draw_leave()
        display.present()
