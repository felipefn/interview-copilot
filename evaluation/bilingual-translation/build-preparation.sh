#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
out="${1:?Supply a temporary directory}"
bundle="$out/Translation Resources.app/Contents"
mkdir -p "$bundle/MacOS"
.venv/bin/python - "$bundle" <<'PY'
from pathlib import Path
import plistlib
import sys
with (Path(sys.argv[1]) / "Info.plist").open("wb") as file:
    plistlib.dump({"CFBundleIdentifier": "local.interviewcopilot.translation.resources.evaluation",
                   "CFBundleExecutable": "PrepareLanguages", "CFBundleName": "Translation Resources Evaluation",
                   "CFBundlePackageType": "APPL"}, file)
PY
swiftc -parse-as-library -target arm64-apple-macos26.4 evaluation/bilingual-translation/PrepareLanguages.swift -o "$bundle/MacOS/PrepareLanguages"
codesign --force --sign - "$out/Translation Resources.app"
