#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
out="${1:?Supply the temporary executable path}"
core=macos-app/Sources/InterviewCopilotCore
swiftc -parse-as-library -target arm64-apple-macos26.0 -swift-version 6 \
  "$core/Models/TranslationPreferences.swift" "$core/Services/LocalTranslationService.swift" \
  "$core/Services/TranslationDocument.swift" evaluation/bilingual-translation/TranslationProbe.swift \
  -o "$out"
