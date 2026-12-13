#!/bin/sh
set -eu
cd "$(dirname "$0")/../.."
export DEVELOPER_DIR="${DEVELOPER_DIR:-/Applications/Xcode.app/Contents/Developer}"
out="${1:?Supply an empty temporary fixture directory}"
app="$out/Profile Fixture.app"
mkdir -p "$out/Sources" "$out/Tests/InterviewCopilotCoreTests" "$app/Contents/MacOS"
cp macos-app/Package.swift "$out/Package.swift"
cp -R macos-app/Sources/InterviewCopilot macos-app/Sources/InterviewCopilotCore "$out/Sources/"
cp macos-app/Tests/InterviewCopilotCoreTests/ProtocolTests.swift "$out/Tests/InterviewCopilotCoreTests/"
cp evaluation/cv-profile-editor/ProfileHarness.swift "$out/Sources/InterviewCopilot/"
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
            ProcessInfo.processInfo.environment["IC_CV_DIRECTORY"] ?? "/nonexistent").appending(path: "history"))
    """),
    ("NSApp.setActivationPolicy(.regular)", """NSApp.setActivationPolicy(.regular)
        Task { await ProfileHarness.run(model) }"""),
])
replace(sources / "InterviewCopilotApp.swift", [
    ("PracticeView(model: delegate.model)", "PracticeView(model: delegate.model, professionalProfileStore: ProfileHarness.store)"),
])
replace(sources / "Views/PracticeView.swift", [
    ('.accessibilityIdentifier("open-professional-profile")',
     '.accessibilityIdentifier("open-professional-profile").background(ProfileProbe(id: "open"))'),
])
editor = sources / "Views/ProfessionalProfileEditor.swift"
identifiers = ["import-professional-cv", "edit-professional-record", "delete-professional-record",
               "apply-professional-record", "confirm-professional-record", "save-professional-profile",
               "professional-record-title", "confirm-delete-professional-record"]
replace(editor, [
    (f'.accessibilityIdentifier("{identifier}")',
     f'.accessibilityIdentifier("{identifier}").background(ProfileProbe(id: "{identifier}"))')
    for identifier in identifiers
] + [
    ('Button("Import CV") { showPDFPicker = true }',
     'Button("Import CV") { ProfileHarness.importClicked = true; importFile(.success(ProfileHarness.pdf), pdf: true) }'),
    ('profile = baseline ?? ProfessionalProfile()', 'profile = baseline ?? ProfessionalProfile(); ProfileHarness.editorLoaded = true'),
    ('document = imported', 'document = imported; ProfileHarness.importedCount = suggested.count'),
    ('.tag(record.id)', '.background(ProfileProbe(id: record.title)).tag(record.id)'),
    ('profile.records.append(contentsOf: suggested)', """profile.records.append(contentsOf: suggested)
            ProfileHarness.requestDeletion = {
                selectedID = suggested.last?.id
                deleteID = selectedID
            }
            ProfileHarness.confirmDeletion = deleteSelected
            """),
])
with Path("macos-app/Info.plist").open("rb") as file:
    info = plistlib.load(file)
info["CFBundleIdentifier"] = "local.interviewcopilot.profile.evaluation"
with (root / "Profile Fixture.app/Contents/Info.plist").open("wb") as file:
    plistlib.dump(info, file)
PY
swift build --disable-sandbox --package-path "$out"
bin=$(swift build --disable-sandbox --package-path "$out" --show-bin-path)
cp "$bin/InterviewCopilot" "$app/Contents/MacOS/InterviewCopilot"
codesign --force --sign - "$app"
codesign --verify "$app"
/usr/bin/say -v Samantha -o "$out/question.aiff" "Tell me about your experience with durable outbox queues."
