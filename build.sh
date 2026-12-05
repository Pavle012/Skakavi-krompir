#!/bin/bash

python3 -m venv .venv 2>/dev/null
source .venv/bin/activate

# 1. Install dependencies (if needed)
pip install -r requirements.txt nuitka==4.4.1

# 2. Cleanup old builds
rm -rf dist
mkdir -p dist

# 3. Build it
python3 -m nuitka --onefile \
    --jobs=4 \
    --include-data-dir=assets=assets \
    --enable-plugin=tk-inter \
    --output-dir=dist \
    -o game \
    game/main.py
