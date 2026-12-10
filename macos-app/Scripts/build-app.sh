#!/bin/sh
set -eu

app_root="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
swift build --package-path "$app_root"
bin_path="$(swift build --package-path "$app_root" --show-bin-path)"
bundle="$app_root/.build/Interview Copilot.app"
mkdir -p "$bundle/Contents/MacOS"
cp "$app_root/Info.plist" "$bundle/Contents/Info.plist"
cp "$bin_path/InterviewCopilot" "$bundle/Contents/MacOS/InterviewCopilot"
codesign --force --sign - "$bundle"
printf '%s\n' "$bundle"
