#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
out="${1:?Supply an empty temporary fixture directory}"
app="$out/Job Modes Fixture.app"
mkdir -p "$out/Sources" "$out/Tests/InterviewCopilotCoreTests" "$app/Contents/MacOS"
cp macos-app/Package.swift "$out/Package.swift"
cp -R macos-app/Sources/InterviewCopilot macos-app/Sources/InterviewCopilotCore "$out/Sources/"
cp macos-app/Tests/InterviewCopilotCoreTests/ProtocolTests.swift "$out/Tests/InterviewCopilotCoreTests/"
cp evaluation/job-interview-modes/JobModesHarness.swift "$out/Sources/InterviewCopilot/"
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
            ProcessInfo.processInfo.environment["IC_JI_DIRECTORY"] ?? "/nonexistent").appending(path: "history"))
    """),
    ("NSApp.setActivationPolicy(.regular)", """NSApp.setActivationPolicy(.regular)
        Task { await JobModesHarness.run(model) }"""),
])
replace(sources / "InterviewCopilotApp.swift", [
    ("PracticeView(model: delegate.model)", "PracticeView(model: delegate.model, jobDescriptionStore: JobModesHarness.store)"),
])
for name, identifiers in [
    ("PracticeView", ["open-job-description", "active-interview-type"]),
    ("JobDescriptionEditor", ["job-description-text", "save-job-description"]),
    ("SidebarView", ["interview-type-picker"]),
]:
    replace(sources / f"Views/{name}.swift", [
        (f'.accessibilityIdentifier("{identifier}")',
         f'.accessibilityIdentifier("{identifier}").background(JobModesProbe(id: "{identifier}"))')
        for identifier in identifiers
    ])
replace(sources / "Views/SidebarView.swift", [
    ('Picker("Interview type", selection: $model.configuration.interviewType)',
     'Picker("Interview type", selection: JobModesHarness.track($model.configuration.interviewType))'),
])
replace(sources / "Views/JobDescriptionEditor.swift", [
    ('.accessibilityLabel("Job description text")',
     '.accessibilityLabel("Job description text").onAppear { JobModesHarness.removeJob = remove }'),
])
with Path("macos-app/Info.plist").open("rb") as file:
    info = plistlib.load(file)
info["CFBundleIdentifier"] = "local.interviewcopilot.job-modes.evaluation"
with (root / "Job Modes Fixture.app/Contents/Info.plist").open("wb") as file:
    plistlib.dump(info, file)
PY
swift build --disable-sandbox --package-path "$out"
bin=$(swift build --disable-sandbox --package-path "$out" --show-bin-path)
cp "$bin/InterviewCopilot" "$app/Contents/MacOS/InterviewCopilot"
codesign --force --sign - "$app"
codesign --verify "$app"
/usr/bin/say -v Samantha -o "$out/hr.aiff" "Tell me about yourself."
/usr/bin/say -v Samantha -o "$out/technical.aiff" "How does a database index improve query performance?"
/usr/bin/say -v Samantha -o "$out/hiring-manager.aiff" "How would you decide whether to roll back a risky release?"
/usr/bin/say -v Samantha -o "$out/mixed.aiff" "Tell me about your experience with durable outbox queues."
