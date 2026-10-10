#!/bin/bash
set -euo pipefail
repo_dir="$(cd "$(dirname "$0")/.." && pwd)"
app_dir="${GENSHIN_BUILD_DIR:-$repo_dir/build-macos}/原神小助手.app"
if [[ ! -x "$app_dir/Contents/MacOS/GenshinAssistant" ]]; then
  bash "$repo_dir/scripts/build-macos.sh"
fi
export GENSHIN_PROJECT_ROOT="$repo_dir"
export GENSHIN_PYTHON="${GENSHIN_PYTHON:-$repo_dir/.venv/bin/python}"
exec "$app_dir/Contents/MacOS/GenshinAssistant"
