#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
swift build --disable-sandbox --package-path macos-app
bin=$(swift build --disable-sandbox --package-path macos-app --show-bin-path)
build_probe() {
  source_file=$1
  out=$2
  if [ -f "$bin/InterviewCopilotCore.o" ]; then
    set -- -I "$bin" "$bin/InterviewCopilotCore.o"
  else
    set -- -I "$bin/Modules" "$bin"/InterviewCopilotCore.build/*.swift.o
  fi
  xcrun swiftc -target arm64-apple-macosx26.0 -parse-as-library -swift-version 6 \
    "evaluation/stability/$source_file" "$@" -lsqlite3 -o "$out"
  printf 'Stability binary: %s\n' "$out"
}
build_probe Replay.swift macos-app/.build/stability-replay
build_probe PrivacyCheck.swift macos-app/.build/stability-privacy
