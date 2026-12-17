#!/bin/sh
set -eu

app_root="$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
if swift build --package-path "$app_root" --product InterviewCopilot >&2; then
    bin_path="$(swift build --package-path "$app_root" --show-bin-path)"
else
    status=$?
    printf 'InterviewCopilot build failed (exit %s). No new bundle was created.\n' "$status" >&2
    exit "$status"
fi
bundle="$app_root/.build/Interview Copilot.app"
mkdir -p "$bundle/Contents/MacOS"
cp "$app_root/Info.plist" "$bundle/Contents/Info.plist"
cp "$bin_path/InterviewCopilot" "$bundle/Contents/MacOS/InterviewCopilot"
codesign --force --sign - "$bundle"
printf '%s\n' "$bundle"
