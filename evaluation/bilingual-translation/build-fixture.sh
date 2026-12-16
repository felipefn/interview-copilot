#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
out="${1:?Supply an empty temporary fixture directory}"
app="$out/Translation Fixture.app"
mkdir -p "$out/Sources" "$out/Tests/InterviewCopilotCoreTests" "$app/Contents/MacOS"
cp macos-app/Package.swift "$out/Package.swift"
cp -R macos-app/Sources/InterviewCopilot macos-app/Sources/InterviewCopilotCore "$out/Sources/"
cp macos-app/Tests/InterviewCopilotCoreTests/ProtocolTests.swift "$out/Tests/InterviewCopilotCoreTests/"
cp evaluation/bilingual-translation/TranslationHarness.swift "$out/Sources/InterviewCopilot/"
.venv/bin/python - "$out" <<'PY'
from pathlib import Path
import plistlib
import sys

root = Path(sys.argv[1])
sources = root / "Sources/InterviewCopilot"

def replace(file, changes):
    text = file.read_text()
    for before, after in changes:
        if text.count(before) != 1:
            raise SystemExit(f"Update the fixture hook in {file.name}")
        text = text.replace(before, after)
    file.write_text(text)

replace(sources / "InterviewCopilotApp.swift", [
    ("settingsStore: SettingsStore(), historyStore: SessionHistoryStore()", """
        historyStore: SessionHistoryStore(directory: URL(fileURLWithPath:
            ProcessInfo.processInfo.environment["IC_TR_DIRECTORY"] ?? "/nonexistent").appending(path: "history"))
    """),
    ("NSApp.setActivationPolicy(.regular)", """NSApp.setActivationPolicy(.regular)
        Task { await TranslationHarness.run(model) }"""),
])
replace(sources / "InterviewCopilotApp.swift", [
    ('?? "/nonexistent").appending(path: "history"))',
     '?? "/nonexistent").appending(path: "history")), translationService: TranslationHarness.service'),
])
replace(sources / "Views/PracticeView.swift", [
    (f'.accessibilityIdentifier("{identifier}")',
     f'.accessibilityIdentifier("{identifier}").background(TranslationProbeView(id: "{identifier}"))')
    for identifier in ["toggle-live-translations", "selected-live-answer"]
])
marker = r'live-translation-\(part.rawValue)'
replace(sources / "Views/TranslationViews.swift", [
    (f'.accessibilityIdentifier("{marker}")',
     f'.accessibilityIdentifier("{marker}").background(TranslationProbeView(id: "{marker}"))'),
])
with Path("macos-app/Info.plist").open("rb") as file:
    info = plistlib.load(file)
info["CFBundleIdentifier"] = "local.interviewcopilot.translation.evaluation"
with (root / "Translation Fixture.app/Contents/Info.plist").open("wb") as file:
    plistlib.dump(info, file)
PY
swift build --disable-sandbox --package-path "$out"
bin=$(swift build --disable-sandbox --package-path "$out" --show-bin-path)
cp "$bin/InterviewCopilot" "$app/Contents/MacOS/InterviewCopilot"
codesign --force --sign - "$app"
codesign --verify "$app"
/usr/bin/say -v Samantha -o "$out/index.aiff" "What is a database index?"
/usr/bin/say -v Samantha -o "$out/payment.aiff" "How do you make a payment retry idempotent?"
