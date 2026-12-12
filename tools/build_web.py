#!/usr/bin/env python3
"""Build the browser version with Pygbag: ``python tools/build_web.py``.

The result lands in ``build/web/app/build/web/`` and ``server.py`` serves it (see ``SKAKAVI_WEB_PORT``).
The Python/pygame runtime itself is downloaded by the player's browser from the Pygbag CDN.
"""

import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP = os.path.join(ROOT, "build", "web", "app")  # the folder name becomes the .apk name

HEAD = """<style>
  body { background: #0c0c16; touch-action: none; overscroll-behavior: none; }
  #sk-rotate { display: none; position: fixed; left: 0; right: 0; bottom: 8px; z-index: 50; text-align: center;
               color: #ccd; font: 14px sans-serif; pointer-events: none; }
  @media (orientation: portrait) and (pointer: coarse) { #sk-rotate { display: block; } }
</style>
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


def main() -> None:
    stage()
    command = [sys.executable, "-m", "pygbag", "--build", "--title", "Skakavi Krompir", "--ume_block", "1"]
    if os.environ.get("PYGBAG_CDN"):
        command += ["--cdn", os.environ["PYGBAG_CDN"]]
    subprocess.run([*command, APP], check=True)
    index = os.path.join(APP, "build", "web", "index.html")
    with open(index, encoding="utf-8") as fh:
        page = fh.read()
    page = page.replace("</head>", HEAD, 1).replace("<body>", '<body>\n<div id="sk-rotate">⟳ 📱</div>', 1)
    with open(index, "w", encoding="utf-8") as fh:
        fh.write(page)
    print("Web build ready:", os.path.dirname(index))


if __name__ == "__main__":
    main()
