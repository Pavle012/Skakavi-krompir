"""Settings screen (a pygame overlay; tkinter is only used for file pickers)."""

import os
import shutil

import pygame

from game import fonts, i18n, pygame_ui, settings, sim
from game.i18n import t
from shared import dependencies, updater, web
from shared.version import __version__


async def _upload_font():
    path = await pygame_ui.pick_file(t("settings.pick_font"), ((t("settings.font_files"), "*.ttf"), ("*", "*.*")))
    if path:
        shutil.copyfile(path, os.path.join(dependencies.get_user_data_dir(), "font.ttf"))
        fonts.clear()


async def _upload_image():
    path = await pygame_ui.pick_file(t("settings.pick_potato"), ((t("settings.png_files"), "*.png"), ("*", "*.*")))
    if path:
        data_dir = dependencies.get_user_data_dir()
        target = os.path.join(data_dir, "potato.png")
        if web.IS_WEB:  # phone photos are big: shrink so the file fits in browser storage
            try:
                image = pygame.image.load(path)
            except pygame.error:
                return
            factor = min(1.0, 256 / max(image.get_size()))
            size = (max(1, int(image.get_width() * factor)), max(1, int(image.get_height() * factor)))
            pygame.image.save(pygame.transform.scale(image, size), target)
            return
        shutil.copyfile(path, target)
        from PIL import Image

        with Image.open(target) as img:
            img.save(os.path.join(data_dir, "potato.ico"), format="ICO", sizes=[(64, 64)])
        dependencies.load_global_icon_pil()


async def _upload_sound(sound_type):
    path = await pygame_ui.pick_file(t("settings.pick_sound"), ((t("settings.audio_files"), "*.ogg" if web.IS_WEB else "*.wav *.mp3"), ("*", "*.*")))
    if not path:
        return
    dest_dir = dependencies.get_user_sounds_dir()
    for ext in (".ogg", ".wav", ".mp3"):
        old = os.path.join(dest_dir, f"{sound_type}{ext}")
        if os.path.exists(old):
            os.remove(old)
    shutil.copyfile(path, os.path.join(dest_dir, sound_type + os.path.splitext(path)[1]))


def _labels(prefix, options):
    return {o: t(f"{prefix}.{o}") for o in options}


async def start() -> None:
    """Show the settings screen and persist the result. Only settings are reset by 'Reset'."""
    current = settings.to_ui(settings.load(force=True))

    def do_reset():
        current.update(settings.to_ui(settings.DEFAULTS))

    def number(key, label, step=1, fmt="{}"):
        _typ, default, lo, hi, _ = settings.SCHEMA[key]
        kind = "int" if isinstance(default, int) and not isinstance(default, bool) else "float"
        return {"type": kind, "key": key, "label": label, "min": lo, "max": hi,
                "step": step, "default": default, "display_fmt": fmt}

    def sound_action(label_key, stem):
        return {"type": "action", "label": t(label_key), "btn_label": t("settings.browse"),
                "action": lambda: _upload_sound(stem)}

    async def check_updates_now():
        from game import updates  # imported here: it pulls in the whole menu code

        await updates.check_now()

    defs = [
        {"type": "section", "label": t("settings.sec_gameplay")},
        {"type": "select", "key": "difficulty", "label": t("settings.difficulty"),
         "options": list(sim.DIFFICULTIES), "labels": _labels("difficulty", sim.DIFFICULTIES)},
        {"type": "select", "key": "game_mode", "label": t("settings.game_mode"),
         "options": list(sim.GAME_MODES), "labels": _labels("mode", sim.GAME_MODES)},
        {"type": "bool", "key": "auto_pause", "label": t("settings.auto_pause")},
        {"type": "section", "label": t("settings.sec_display")},
        number("max_fps", t("settings.max_fps"), step=10),
        {"type": "select", "key": "ui_scale", "label": t("settings.ui_scale"),
         "options": [str(c) for c in settings.SCALE_CHOICES],
         "labels": {str(c): (t("settings.scale_fit") if c == 0 else f"{c:g}x") for c in settings.SCALE_CHOICES}},
        {"type": "bool", "key": "fullscreen", "label": t("settings.fullscreen")},
        {"type": "bool", "key": "sharp", "label": t("settings.sharp")},
        {"type": "select", "key": "effects", "label": t("settings.effects"), "options": ["full", "low"],
         "labels": {k: t(f"settings.effects_{k}") for k in ("full", "low")}},
        {"type": "bool", "key": "show_fps", "label": t("settings.show_fps")},
        {"type": "section", "label": t("settings.sec_controls")},
        {"type": "key", "key": "key_jump", "label": t("settings.key_jump")},
        {"type": "key", "key": "key_pause", "label": t("settings.key_pause")},
        {"type": "section", "label": t("settings.sec_audio")},
        {"type": "slider", "key": "volume", "label": t("settings.volume"), "min": 0.0, "max": 1.0},
        {"type": "bool", "key": "muted", "label": t("settings.muted")},
        {"type": "section", "label": t("settings.sec_general")},
        {"type": "select", "key": "language", "label": t("settings.language"),
         "options": list(settings.LANGUAGES), "labels": i18n.LANGUAGE_NAMES},
        {"type": "bool", "key": "discord_rich_presence", "label": t("settings.discord")},
        {"type": "action", "label": t("settings.reset"), "btn_label": t("settings.reset_btn"), "action": do_reset},
        {"type": "section", "label": t("settings.sec_assets")},
        {"type": "action", "label": t("settings.upload_font"), "btn_label": t("settings.browse"), "action": _upload_font},
        {"type": "action", "label": t("settings.upload_potato"), "btn_label": t("settings.browse"), "action": _upload_image},
        sound_action("settings.upload_jump", "jump"),
        sound_action("settings.upload_death", "death"),
        sound_action("settings.upload_score", "score"),
        sound_action("settings.upload_powerup", "powerup"),
        sound_action("settings.upload_music", "music"),
        {"type": "section", "label": t("settings.sec_about")},
        {"type": "info", "label": t("settings.version"), "value": f"v{__version__}"},
    ]
    if updater.can_self_update():  # only a compiled desktop build can replace itself
        defs += [
            {"type": "bool", "key": "check_updates", "label": t("settings.check_updates")},
            {"type": "action", "label": t("settings.check_now"), "btn_label": t("settings.check_btn"),
             "action": check_updates_now},
        ]
    if web.IS_WEB:  # the browser decides window size and frame rate
        hidden = {"max_fps", "ui_scale", "fullscreen", "discord_rich_presence"}
        defs = [d for d in defs if d.get("key") not in hidden]
    else:  # on the desktop every render scale is already drawn sharply
        defs = [d for d in defs if d.get("key") != "sharp"]
    updated = await pygame_ui.draw_settings_screen(defs, current)
    settings.save(settings.from_ui(updated))
    i18n.set_language(settings.get("language"))
