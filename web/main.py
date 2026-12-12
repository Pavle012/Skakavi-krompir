"""Browser entry point. ``tools/build_web.py`` copies this next to ``game/`` and runs Pygbag on the folder."""

import asyncio
import os
import sys

import pygame  # noqa: F401  (Pygbag looks here to decide what to load)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))



async def main() -> None:
    try:
        from game import app

        await app.main()
    except BaseException:
        import platform
        import traceback

        platform.window.console.error(traceback.format_exc())  # otherwise the page just freezes
        raise


asyncio.run(main())
