#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
out=evaluation/lifecycle-reliability/runs/fixture
mkdir -p "$out/Sources" "$out/Lifecycle Fixture.app/Contents/MacOS"
cp macos-app/Package.swift "$out/Package.swift"
cp -R macos-app/Sources/InterviewCopilot macos-app/Sources/InterviewCopilotCore "$out/Sources/"
mkdir -p "$out/Tests/InterviewCopilotCoreTests"
cp macos-app/Tests/InterviewCopilotCoreTests/ProtocolTests.swift "$out/Tests/InterviewCopilotCoreTests/"
cp evaluation/lifecycle-reliability/AppLifecycleHarness.swift "$out/Sources/InterviewCopilot/"
.venv/bin/python - "$out" <<'PY'
from pathlib import Path
import plistlib
import sys
root = Path(sys.argv[1])
delegate = root / "Sources/InterviewCopilot/InterviewCopilotApp.swift"
code = delegate.read_text()
code = code.replace("settingsStore: SettingsStore(), historyStore: SessionHistoryStore()", """
historyStore: SessionHistoryStore(directory: URL(fileURLWithPath:
    ProcessInfo.processInfo.environment["IC_LIFECYCLE_DIRECTORY"] ?? "/nonexistent").appending(path: "history"))
""")
code = code.replace("NSApp.setActivationPolicy(.regular)", """NSApp.setActivationPolicy(.regular)
        Task { await AppLifecycleHarness.run(model) }""")
code = code.replace("sender.terminate(nil)", """AppLifecycleHarness.mark("termination-cleaned", ["state": model.state.rawValue, "has_session": model.hasSession])
            sender.terminate(nil)""")
if any(marker not in code for marker in ('IC_LIFECYCLE_DIRECTORY', 'AppLifecycleHarness.run', 'termination-cleaned')):
    raise SystemExit("The SwiftUI delegate changed. Update the disposable fixture hooks before running.")
delegate.write_text(code)
with Path("macos-app/Info.plist").open("rb") as file:
    info = plistlib.load(file)
info["CFBundleIdentifier"] = "local.interviewcopilot.lifecycle.evaluation"
with (root / "Lifecycle Fixture.app/Contents/Info.plist").open("wb") as file:
    plistlib.dump(info, file)
PY
swift build --disable-sandbox --package-path "$out"
bin=$(swift build --disable-sandbox --package-path "$out" --show-bin-path)
app="$out/Lifecycle Fixture.app"
cp "$bin/InterviewCopilot" "$out/InterviewCopilot.next"
mv "$out/InterviewCopilot.next" "$app/Contents/MacOS/InterviewCopilot"
codesign --force --sign - "$app"
codesign --verify "$app"
