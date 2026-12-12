"""Entry point of the game (also the Nuitka build target): ``python game/main.py``."""

import argparse
import asyncio
import os
import sys

_project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)

from shared import dependencies  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description="Skakavi Krompir 3")
    parser.add_argument("--data-dir", type=str, help="Path to a custom data directory")
    args = parser.parse_args()
    if args.data_dir:
        os.makedirs(args.data_dir, exist_ok=True)
        dependencies.set_custom_data_dir(args.data_dir)

    from game import app
    asyncio.run(app.main())


if __name__ == "__main__":
    main()
