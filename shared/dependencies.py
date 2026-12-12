"""Paths, bundled-asset helpers and first-run setup.

Dependencies are *not* installed at runtime any more: ``main.py`` (the launcher)
creates a virtual environment from ``requirements.txt`` when run from source,
and the compiled releases bundle everything.
"""

import os
import shutil
import sys

from shared import web

# PIL is imported lazily inside functions to keep start-up light.

global_icon_pil_image = None  # only global PIL Image
custom_data_dir = None
device_dir = None  # set by game.cloud: the one place that survives between runs

APP_NAME = "SkakaviKrompir"
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def set_custom_data_dir(path):
    global custom_data_dir
    custom_data_dir = path


def set_device_dir(path):
    global device_dir
    device_dir = path


def get_device_dir():
    return device_dir or get_user_data_dir()


def is_compiled():
    """True when running as a compiled executable (PyInstaller, cx_Freeze or Nuitka)."""
    return bool(getattr(sys, "frozen", False)) or "__compiled__" in globals()


def resource_path(relative_path):
    """Absolute path to a bundled resource; works from source and when compiled."""
    if hasattr(sys, "_MEIPASS"):
        base_path = sys._MEIPASS
    elif is_compiled():
        base_path = os.path.dirname(sys.executable)
    else:
        base_path = PROJECT_ROOT
    return os.path.join(base_path, relative_path)


def get_assets_dir():
    return resource_path("assets")


def get_user_data_dir():
    """Per-user data directory (created on demand)."""
    if custom_data_dir:
        data_dir = custom_data_dir
    elif web.IS_WEB:
        data_dir = web.DATA_DIR
    elif sys.platform == "win32":
        data_dir = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), APP_NAME)
    else:
        data_dir = os.path.join(os.path.expanduser("~"), ".local", "share", APP_NAME)

    if not os.path.exists(data_dir):
        try:
            os.makedirs(data_dir)
        except PermissionError:
            import tempfile
            data_dir = tempfile.gettempdir()
    return data_dir


def get_user_sounds_dir():
    """Directory for user-uploaded sounds (created on demand)."""
    path = os.path.join(get_user_data_dir(), "sounds")
    os.makedirs(path, exist_ok=True)
    return path


def find_sound(stem, extensions=(".ogg", ".wav", ".mp3") if web.IS_WEB else (".wav", ".mp3", ".ogg")):
    """Path of a custom or bundled sound called ``stem`` (custom ones win), or None."""
    for directory in (get_user_sounds_dir(), get_assets_dir()):
        for ext in extensions:
            path = os.path.join(directory, stem + ext)
            if os.path.exists(path):
                return path
    return None


def get_potato_path():
    """The custom potato image if the user uploaded one, else the bundled one."""
    custom = os.path.join(get_user_data_dir(), "potato.png")
    return custom if os.path.exists(custom) else resource_path("assets/potato.png")


def get_font_path():
    custom = os.path.join(get_user_data_dir(), "font.ttf")
    return custom if os.path.exists(custom) else resource_path("assets/font.ttf")


def get_global_icon_pil():
    return global_icon_pil_image


def load_global_icon_pil():
    global global_icon_pil_image
    if web.IS_WEB:
        return
    from PIL import Image  # lazy import
    icon_path = get_potato_path()
    if not os.path.exists(icon_path):
        icon_path = resource_path("assets/potato.png")
    if os.path.exists(icon_path):
        global_icon_pil_image = Image.open(icon_path)
        ico_path = os.path.join(get_device_dir(), "potato.ico")
        if not os.path.exists(ico_path):
            global_icon_pil_image.save(ico_path, format="ICO", sizes=[(256, 256)])
    else:
        print(f"Warning: icon file not found at {icon_path}.")


def copy_default_assets():
    """Copy the default potato/font into the user directory so they can be customised."""
    user_data_dir = get_user_data_dir()
    for asset in ("potato.png", "font.ttf"):
        dest = os.path.join(user_data_dir, asset)
        if not os.path.exists(dest):
            src = resource_path(os.path.join("assets", asset))
            if os.path.exists(src):
                shutil.copy(src, dest)


def install_configs():
    """First-run setup: default assets and (on Windows, compiled) a Start-menu shortcut."""
    copy_default_assets()
    create_shortcut()


def create_shortcut():
    """Create a Start-menu shortcut when running as a compiled Windows executable."""
    if not (is_compiled() and sys.platform == "win32"):
        return
    try:
        import winshell
        from win32com.client import Dispatch
    except ModuleNotFoundError:
        print("Could not create shortcut: install winshell and pywin32 to enable it.")
        return

    shortcut_path = os.path.join(winshell.start_menu(), "Skakavi Krompir.lnk")
    if os.path.exists(shortcut_path):
        os.remove(shortcut_path)
    shortcut = Dispatch("WScript.Shell").CreateShortCut(shortcut_path)
    shortcut.Targetpath = sys.executable
    shortcut.WorkingDirectory = os.path.dirname(sys.executable)
    shortcut.IconLocation = os.path.join(get_device_dir(), "potato.ico")
    shortcut.save()
