#!/usr/bin/env python3
"""Build the Android app: ``python tools/build_android.py`` -> ``dist/Skakavi-Krompir-Android.apk``.

The APK is the browser build (``tools/build_web.py``) plus the Python/pygame runtime it normally downloads,
shown by a small WebView activity (``android/``), so it works without a network.

Needs: pygbag, Pillow, a JDK and the Android SDK (``ANDROID_HOME``, or aapt2/dx/zipalign/apksigner on PATH and
``ANDROID_JAR``). To sign with your own key (needed for updates to install over each other) set
``ANDROID_KEYSTORE`` (file path) and ``ANDROID_KEYSTORE_PASSWORD``; the key's alias is ``skakavi``.
"""

import functools
import glob
import http.server
import os
import re
import shutil
import subprocess
import sys
import threading
import urllib.request
import zipfile

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from shared.version import __version__  # noqa: E402

ANDROID = os.path.join(ROOT, "android")
OUT = os.path.join(ROOT, "build", "android")
CACHE = os.path.join(ROOT, "build", "android-runtime")
APK = os.path.join(ROOT, "dist", "Skakavi-Krompir-Android.apk")
API_URL = os.environ.get("SKAKAVI_API_URL", "https://dragon-honest-directly.ngrok-free.app")

# The runtime the browser build loads, from a pinned commit of https://github.com/pygame-web/archives.
# A new pygbag version needs a new list: run the APK and see which files it fails to find.
RUNTIME_URL = "https://raw.githubusercontent.com/pygame-web/archives/5ab484fcee674a99492cceb7bf3340239da63d7a/"
WHEEL = "repo/cp312/pygame_static-1.0-cp312-cp312-wasm32_bi_emscripten.whl"
BUILD_ONLY = ("0.9/default.tmpl", "0.9/favicon.png")  # pygbag reads these while building
RUNTIME = (
    "0.9/pythons.js", "0.9/browserfs.min.js", "0.9/vtx.js", "0.9/vt/xterm.js", "0.9/vt/xterm.css",
    "0.9/vt/xterm-addon-image.js", "0.9/empty.html", "0.9/empty.ogg", "0.9/cpythonrc.py",
    "0.9/cpython312/main.js", "0.9/cpython312/main.data", "0.9/cpython312/main.wasm",
    "repo/index-090-cp312.json", "repo/repodata.json", WHEEL,
)


def fetch_runtime() -> None:
    for name in BUILD_ONLY + RUNTIME:
        path = os.path.join(CACHE, name)
        if os.path.isfile(path):
            continue
        print("Downloading", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        urllib.request.urlretrieve(RUNTIME_URL + name, path + ".part")
        os.replace(path + ".part", path)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def build_web() -> str:
    """The browser build, made against the downloaded runtime. Returns the address pygbag used for it."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=CACHE))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    cdn = f"http://127.0.0.1:{server.server_port}/"
    try:
        subprocess.run([sys.executable, os.path.join(ROOT, "tools", "build_web.py")], check=True,
                       env={**os.environ, "PYGBAG_CDN": cdn + "0.9/"})
    finally:
        server.shutdown()
    return cdn


def stage_assets(cdn: str) -> str:
    assets = os.path.join(OUT, "assets")
    web = os.path.join(ROOT, "build", "web", "app", "build", "web")
    www = os.path.join(assets, "www")
    os.makedirs(www)
    with open(os.path.join(web, "index.html"), encoding="utf-8") as fh:
        page = fh.read()
    archive = re.search(r"app-[0-9a-f]{12}\.apk", page)
    shutil.copy(os.path.join(web, archive.group() if archive else "app.apk"), www)
    shutil.copy(os.path.join(web, "favicon.png"), www)
    page = page.replace(cdn, "https://appassets.androidplatform.net/cdn/")
    script = f'<script>window.SKAKAVI_API = "{API_URL}";</script>\n</head>'
    page = page.replace("</head>", script, 1)
    with open(os.path.join(www, "index.html"), "w", encoding="utf-8") as fh:
        fh.write(page)
    for name in RUNTIME:
        target = os.path.join(assets, "cdn", name)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        shutil.copy(os.path.join(CACHE, name), target)
    return assets


def tool(name: str) -> str:
    home = os.environ.get("ANDROID_HOME", "")
    found = sorted(glob.glob(os.path.join(home, "build-tools", "*", name)), key=version_key) if home else []
    path = found[-1] if found else shutil.which(name)
    if not path:
        raise SystemExit(f"{name} not found: install the Android SDK build tools and set ANDROID_HOME")
    return path


def version_key(path: str) -> list[int]:
    return [int(n) for n in re.findall(r"\d+", path)]


def android_jar() -> str:
    home = os.environ.get("ANDROID_HOME", "")
    found = sorted(glob.glob(os.path.join(home, "platforms", "*", "android.jar")), key=version_key) if home else []
    path = os.environ.get("ANDROID_JAR") or (found[-1] if found else "")
    if not os.path.isfile(path):
        raise SystemExit("android.jar not found: set ANDROID_HOME or ANDROID_JAR")
    return path


def run(*command: str) -> None:
    subprocess.run(command, check=True)


def compile_dex(classes: str) -> str:
    sources = glob.glob(os.path.join(ANDROID, "java", "**", "*.java"), recursive=True)
    run("javac", "--release", "8", "-Xlint:-options", "-classpath", android_jar(), "-d", classes, *sources)
    compiled = glob.glob(os.path.join(classes, "**", "*.class"), recursive=True)
    dex = os.path.join(OUT, "classes.dex")
    try:
        d8 = tool("d8")
    except SystemExit:
        run(tool("dx"), "--dex", "--min-sdk-version=24", f"--output={dex}", classes)
    else:
        run(d8, "--release", "--min-api", "24", "--lib", android_jar(), "--output", OUT, *compiled)
    return dex


def keystore() -> tuple[str, str]:
    path, password = os.environ.get("ANDROID_KEYSTORE"), os.environ.get("ANDROID_KEYSTORE_PASSWORD")
    if path and password:
        return path, password
    print("WARNING: no ANDROID_KEYSTORE, signing with a throwaway key (this APK can't be updated in place)")
    path = os.path.join(OUT, "throwaway.jks")
    run("keytool", "-genkeypair", "-keystore", path, "-storepass", "android", "-keypass", "android", "-alias",
        "skakavi", "-keyalg", "RSA", "-keysize", "2048", "-validity", "10000", "-dname", "CN=Skakavi Krompir")
    return path, "android"


def package(assets: str) -> None:
    res = os.path.join(OUT, "res")
    shutil.copytree(os.path.join(ANDROID, "res"), res)
    os.makedirs(os.path.join(res, "mipmap-xxxhdpi"))
    potato = Image.open(os.path.join(ROOT, "assets", "potato.png")).convert("RGBA")
    potato.thumbnail((176, 176))
    icon = Image.new("RGBA", (192, 192), (0, 0, 0, 0))
    icon.paste(potato, ((192 - potato.width) // 2, (192 - potato.height) // 2))
    icon.save(os.path.join(res, "mipmap-xxxhdpi", "icon.png"))

    compiled = os.path.join(OUT, "res.zip")
    run(tool("aapt2"), "compile", "--dir", res, "-o", compiled)
    unsigned = os.path.join(OUT, "unsigned.apk")
    numbers = (version_key(__version__) + [0, 0, 0])[:3]
    code = numbers[0] * 10000 + numbers[1] * 100 + numbers[2]
    run(tool("aapt2"), "link", "-o", unsigned, "-I", android_jar(), "-A", assets,
        "--manifest", os.path.join(ANDROID, "AndroidManifest.xml"), "--min-sdk-version", "24",
        "--target-sdk-version", "34", "--version-code", str(code), "--version-name", __version__, compiled)
    classes = os.path.join(OUT, "classes")
    os.makedirs(classes)
    dex = compile_dex(classes)
    with zipfile.ZipFile(unsigned, "a", zipfile.ZIP_DEFLATED) as apk:
        apk.write(dex, "classes.dex")
    aligned = os.path.join(OUT, "aligned.apk")
    run(tool("zipalign"), "-f", "4", unsigned, aligned)
    key, password = keystore()
    os.makedirs(os.path.dirname(APK), exist_ok=True)
    os.environ["SKAKAVI_SIGN_PASSWORD"] = password  # not on the command line, where other processes see it
    run(tool("apksigner"), "sign", "--ks", key, "--ks-key-alias", "skakavi", "--ks-pass",
        "env:SKAKAVI_SIGN_PASSWORD", "--key-pass", "env:SKAKAVI_SIGN_PASSWORD", "--out", APK, aligned)
    run(tool("apksigner"), "verify", APK)


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    os.makedirs(OUT)
    fetch_runtime()
    package(stage_assets(build_web()))
    print(f"Android app ready: {APK} ({os.path.getsize(APK) / 1048576:.1f} MB)")


if __name__ == "__main__":
    main()
