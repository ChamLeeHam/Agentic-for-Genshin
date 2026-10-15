#!/bin/bash
set -euo pipefail
repo_dir="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_dir"
python_bin="${GENSHIN_PYTHON_BOOTSTRAP:-python3}"
"$python_bin" -c 'import sys; assert sys.version_info >= (3, 12), "Python 3.12+ required"'
"$python_bin" -m venv .venv
.venv/bin/python -m pip install --cache-dir .pip-cache -e .
.venv/bin/python scripts/install-local-embedding.py
bash scripts/build-macos.sh
