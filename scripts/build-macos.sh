#!/bin/bash
set -euo pipefail
repo_dir="$(cd "$(dirname "$0")/.." && pwd)"
cd "$repo_dir"
output_dir="${GENSHIN_BUILD_DIR:-$repo_dir/build-macos}"
mkdir -p "$output_dir/module-cache"
output_dir="$(cd "$output_dir" && pwd -P)"
app_dir="$output_dir/原神小助手.app"
# A frozen process imports modules lazily from this directory. Replacing it
# underneath a running app can mix old Python code with the new bundle.
running_commands="$(/bin/ps -axo comm=)"
while IFS= read -r command; do
  if [[ "$command" == "$app_dir/Contents/MacOS/GenshinAssistant" || "$command" == "$app_dir/Contents/Resources/backend/assistant_service" ]]; then
    printf '请先退出正在运行的原神小助手，再构建此应用：%s\n' "$app_dir" >&2
    exit 1
  fi
done <<< "$running_commands"
mkdir -p "$app_dir/Contents/MacOS" "$app_dir/Contents/Resources"
swiftc -target "$(uname -m)-apple-macosx14.0" -swift-version 5 -O -module-cache-path "$output_dir/module-cache" \
  macos_ui/Sources/CredentialHelper.swift -o "$output_dir/credential-helper"
codesign --force --sign - --identifier com.genshin-assistant.credentials "$output_dir/credential-helper"
cp "$output_dir/credential-helper" "$app_dir/Contents/Resources/credential-helper"
swiftc -target "$(uname -m)-apple-macosx14.0" -swift-version 5 -O -parse-as-library -module-cache-path "$output_dir/module-cache" \
  macos_ui/Sources/App.swift macos_ui/Sources/Backend.swift macos_ui/Sources/ContentView.swift \
  macos_ui/Sources/RecordsPages.swift macos_ui/Sources/CardsPages.swift macos_ui/Sources/ServicePages.swift macos_ui/Sources/Verification.swift macos_ui/Sources/Appearance.swift \
  macos_ui/Sources/ResinPage.swift macos_ui/Sources/ResinPresentation.swift macos_ui/Sources/PublicContent.swift macos_ui/Sources/PublicPages.swift macos_ui/Sources/CommunityVerification.swift \
  macos_ui/Sources/AIRecordPresentation.swift macos_ui/Sources/AIRecordsPage.swift macos_ui/Sources/ControlSupport.swift macos_ui/Sources/DesktopActions.swift macos_ui/Sources/ModelCapabilityDraft.swift macos_ui/Sources/AIRequestPolicyDraft.swift \
  -o "$app_dir/Contents/MacOS/GenshinAssistant"
cp packaging/macos/Info.plist "$app_dir/Contents/Info.plist"
printf '%s' "$repo_dir" > "$app_dir/Contents/Resources/project-path.txt"
if [[ "${1:-}" == "--bundle" ]]; then
  export PYINSTALLER_CONFIG_DIR="$output_dir/pyinstaller-cache"
  "$repo_dir/.venv/bin/python" -m PyInstaller --noconfirm \
    --workpath "$output_dir/pyinstaller-work" --distpath "$output_dir/frozen" \
    "$repo_dir/packaging/macos/service.spec"
  # Replace the whole backend directory. Copying over signed Mach-O files can
  # retain stale modules and macOS's cached signature for the old inode.
  "$repo_dir/.venv/bin/python" - "$output_dir/frozen/assistant_service" "$app_dir/Contents/Resources/backend" <<'PYTHON'
import shutil, sys, tempfile
from pathlib import Path
source, destination = map(Path, sys.argv[1:])
staging = Path(tempfile.mkdtemp(prefix="backend-stage-", dir=destination.parent))
backup = staging / "previous"
try:
    fresh = staging / "backend"
    shutil.copytree(source, fresh)
    if destination.exists(): destination.rename(backup)
    try: fresh.rename(destination)
    except Exception:
        if backup.exists(): backup.rename(destination)
        raise
finally:
    shutil.rmtree(staging)
PYTHON
fi
icon_dir="$output_dir/AppIcon.iconset"
mkdir -p "$icon_dir"
for size in 16 32 128 256 512; do
  sips -z "$size" "$size" "$repo_dir/native_ui/Assets/app-logo.png" --out "$icon_dir/icon_${size}x${size}.png" >/dev/null
  double_size=$((size * 2))
  sips -z "$double_size" "$double_size" "$repo_dir/native_ui/Assets/app-logo.png" --out "$icon_dir/icon_${size}x${size}@2x.png" >/dev/null
done
"${GENSHIN_PYTHON:-$repo_dir/.venv/bin/python}" "$repo_dir/scripts/create-macos-icon.py" "$icon_dir" "$app_dir/Contents/Resources/AppIcon.icns"
# Keep the helper bundle identifier consistent in local builds.
codesign --force --sign - --identifier com.genshin-assistant.credentials "$app_dir/Contents/Resources/credential-helper"
codesign --force --sign - --deep --identifier com.genshin-assistant.macos "$app_dir"
printf 'Built: %s\n' "$app_dir"
