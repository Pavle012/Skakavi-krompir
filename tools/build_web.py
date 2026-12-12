#!/usr/bin/env python3
"""Build the browser version with Pygbag: ``python tools/build_web.py``.

The result lands in ``build/web/app/build/web/`` and ``server.py`` serves it (see ``SKAKAVI_WEB_PORT``).
The Python/pygame runtime itself is downloaded by the player's browser from the Pygbag CDN.
"""

import hashlib
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "build", "web", "app")  # the folder name becomes the .apk name

HEAD = """<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no, viewport-fit=cover">
<style>
  html, body { margin: 0; overflow: hidden; background: #0c0c16 !important; touch-action: none; overscroll-behavior: none; }
  /* the game picks a resolution with the window's shape; the page just stretches it to fill the window */
  canvas#canvas { position: fixed !important; left: 0 !important; top: 0 !important; margin: 0 !important;
                  width: 100% !important; height: 100% !important; }
  #sk-rotate { display: none; position: fixed; left: 0; right: 0; bottom: 8px; z-index: 50; text-align: center;
               color: #fff; font: 28px sans-serif; pointer-events: none; }
  @media (orientation: portrait) and (pointer: coarse) { #sk-rotate { display: block; } }
</style>
<script>
  // Phones: go fullscreen and turn to landscape on a tap (browsers only allow it from one).
  addEventListener("pointerup", () => {
    if (!matchMedia("(pointer: coarse) and (orientation: portrait)").matches) return;
    const el = document.documentElement;
    if (!el.requestFullscreen) return;  // iPhone: turn the phone by hand
    el.requestFullscreen().then(() => screen.orientation.lock("landscape")).catch(() => {});
  }, true);
</script>
</head>"""


def stage() -> None:
    shutil.rmtree(APP, ignore_errors=True)
    skip = shutil.ignore_patterns("__pycache__", "*.pyc")
    for folder in ("game", "shared"):
        shutil.copytree(os.path.join(ROOT, folder), os.path.join(APP, folder), ignore=skip)
    assets = os.path.join(ROOT, "assets")

    def only_ogg(directory, names):  # browsers get the .ogg version of each sound
        stems = {os.path.splitext(n)[0] for n in names if n.endswith(".ogg")}
        return [n for n in names if n.endswith((".wav", ".mp3")) and os.path.splitext(n)[0] in stems]

    shutil.copytree(assets, os.path.join(APP, "assets"), ignore=only_ogg)
    shutil.copy(os.path.join(ROOT, "web", "main.py"), APP)


def versioned_archive(out: str, page: str) -> str:
    """Name the game archive after its contents, so no browser or CDN can serve an old one.
    (Cloudflare caches ``.apk`` files by default, while the page itself is always fresh.)"""
    with open(os.path.join(out, "app.apk"), "rb") as fh:
        name = f"app-{hashlib.sha256(fh.read()).hexdigest()[:12]}.apk"
    os.replace(os.path.join(out, "app.apk"), os.path.join(out, name))
    if 'apk = "app.apk"' not in page:
        raise SystemExit("Pygbag's page template changed: can't version the game archive")
    print("Game archive:", name)
    return page.replace('apk = "app.apk"', f'apk = "{name}"', 1)


def main() -> None:
    stage()
    command = [sys.executable, "-m", "pygbag", "--build", "--title", "Skakavi Krompir", "--ume_block", "1"]
    if os.environ.get("PYGBAG_CDN"):
        command += ["--cdn", os.environ["PYGBAG_CDN"]]
    subprocess.run([*command, APP], check=True)
    index = os.path.join(APP, "build", "web", "index.html")
    with open(index, encoding="utf-8") as fh:
        page = fh.read()
    page = versioned_archive(os.path.dirname(index), page)
    # we size the canvas ourselves (Pygbag would keep it at a fixed 16:9 shape)
    if "user_canvas_managed : 0" not in page:
        raise SystemExit("Pygbag's page template changed: can't take over the canvas size")
    page = page.replace("user_canvas_managed : 0", "user_canvas_managed : 1", 1)
    page = page.replace("</head>", HEAD, 1).replace("<body>", '<body>\n<div id="sk-rotate">⟳ 📱</div>', 1)
    with open(index, "w", encoding="utf-8") as fh:
        fh.write(page)
    print("Web build ready:", os.path.dirname(index))


if __name__ == "__main__":
    main()
