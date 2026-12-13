import AppKit
import Darwin
import Foundation
import InterviewCopilotCore
import SwiftUI

@MainActor
struct RegenerationProbe: NSViewRepresentable {
    let id: String
    static let views = NSMapTable<NSString, NSView>.strongToWeakObjects()

    func makeNSView(context: Context) -> NSView { ProbeView() }

    func updateNSView(_ view: NSView, context: Context) {
        Self.views.setObject(view, forKey: id as NSString)
    }

    private final class ProbeView: NSView {
        override func hitTest(_ point: NSPoint) -> NSView? { nil }
    }
}

@MainActor
enum RegenerationHarness {
    private enum Failure: Error { case timeout(String), check(String), audio }

    static func run(_ model: SessionViewModel) async {
        let env = ProcessInfo.processInfo.environment
        guard let project = env["IC_REGEN_PROJECT"], let fixture = env["IC_REGEN_DIRECTORY"] else { return }
        let directory = URL(fileURLWithPath: fixture, isDirectory: true)
        do {
            try await wait("SwiftUI window", 15) { window != nil }
            window?.makeKeyAndOrderFront(nil)
            NSApp.activate()

            model.configuration.project = URL(fileURLWithPath: project, isDirectory: true)
            model.configuration.profile = .ai
            model.configuration.model = .qwen9B
            model.configuration.inspectAnswers = true
            model.setHistoryEnabled(false)
            model.start()
            try await wait("capture ready", 35) {
                model.state == .error || (model.state == .listening && model.diagnostic?.contains("Transcribing") == true)
            }
            try check(model.state == .listening, "capture ready")
            record("window-ready", ["visible": window?.isVisible == true, "peak_rss_bytes": peakRSS()])

            try await play(1, directory, model)
            model.requestAnswer()
            try await wait("first complete", 55) {
                model.selectedQuestion?.status == .completed && model.answerInspection?.status == "completed"
            }
            guard let first = model.selectedGeneration, let questionID = model.selectedQuestionID else {
                throw Failure.check("first question")
            }
            let original = first.original
            let originalAnswer = first.response
            let correction = "What is a covering index in PostgreSQL? Explain index-only scans."
            try check(original != correction && !originalAnswer.isEmpty, "synthetic input")
            try await click("edit-live-question")
            try await wait("editor appeared", 5) { model.questionDraft != nil }
            try await wait("native text editor mounted", 5) { textEditor(in: window?.contentView) != nil }
            guard let editor = textEditor(in: window?.contentView) else { throw Failure.check("editor") }
            window?.makeFirstResponder(editor)
            editor.selectAll(nil)
            editor.insertText(correction, replacementRange: editor.selectedRange())
            try await wait("SwiftUI bound draft", 5) { model.questionDraft == correction }
            try await play(2, directory, model)
            try check(model.questionDraft == correction && model.selectedQuestionID == questionID, "editor survives capture")
            record("correction-entered-during-capture", ["transcript_segments": model.transcript.count])

            try await click("submit-live-question-correction")
            try await wait("regenerated answer", 60) {
                model.selectedGeneration?.id != first.id && model.selectedGeneration?.status == .completed &&
                    model.answerInspection?.generationID == model.selectedGeneration?.id
            }
            guard let second = model.selectedGeneration else { throw Failure.check("second version") }
            try check(model.selectedQuestionID == questionID && model.selectedQuestion?.original == original &&
                      model.generationsForSelection.count == 2, "one question with two versions")
            try check(second.provenance?.source == .corrected && second.provenance?.inputText == correction &&
                      second.interpreted == correction && second.configuration?.model == "qwen3.5-9b-mlx",
                      "effective corrected question and model")
            try check(model.answerInspection?.sections.first(where: { $0.id == "Displayed answer" })?.text == second.response
                      && second.metrics != nil && second.retrieval != nil, "second version metadata")
            record("regenerated", summary(second).merging(["versions": 2, "exact_correction_used": true]) { value, _ in value })

            await model.shutdown()
            model.selectGeneration(first.id)
            try check(model.response == originalAnswer && model.answerInspection?.generationID == first.id &&
                      model.state == .idle && !model.canRegenerate, "first version available after Stop")
            try check(!FileManager.default.fileExists(atPath: directory.appending(path: "history").path), "no SQLite created")
            record("passed", ["sqlite_created": false, "original_preserved": true])
        } catch {
            record("failed", ["check": String(describing: error), "state": model.state.rawValue,
                              "diagnostic_code": model.failureDiagnostic ?? "", "error": model.error ?? ""])
            await model.shutdown()
        }
        NSApp.terminate(nil)
    }

    private static var window: NSWindow? {
        NSApp.windows.first { $0.title == "Interview Copilot" && $0.isVisible }
    }

    private static func textEditor(in view: NSView?) -> NSTextView? {
        guard let view else { return nil }
        if let editor = view as? NSTextView, editor.isEditable, !editor.isFieldEditor { return editor }
        for child in view.subviews {
            if let editor = textEditor(in: child) { return editor }
        }
        return nil
    }

    private static func check(_ condition: Bool, _ label: String) throws {
        if !condition { throw Failure.check(label) }
    }

    private static func click(_ id: String) async throws {
        try await wait("rendered button", 5) { RegenerationProbe.views.object(forKey: id as NSString)?.window === window }
        guard let view = RegenerationProbe.views.object(forKey: id as NSString), let window = view.window else {
            throw Failure.check("button anchor")
        }
        let point = view.convert(NSPoint(x: view.bounds.midX, y: view.bounds.midY), to: nil)
        for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
            guard let event = NSEvent.mouseEvent(with: type, location: point, modifierFlags: [],
                                                timestamp: ProcessInfo.processInfo.systemUptime,
                                                windowNumber: window.windowNumber, context: nil,
                                                eventNumber: 1, clickCount: 1, pressure: type == .leftMouseDown ? 1 : 0) else {
                throw Failure.check("mouse event")
            }
            window.sendEvent(event)
        }
    }

    private static func play(_ index: Int, _ directory: URL, _ model: SessionViewModel) async throws {
        let previous = Set(model.transcript.filter(\.final).map(\.id))
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/afplay")
        process.arguments = [directory.appending(path: "question-\(index).aiff").path]
        let (exit, notify) = AsyncStream<Int32>.makeStream()
        process.terminationHandler = { process in
            notify.yield(process.terminationStatus)
            notify.finish()
        }
        try process.run()
        for await status in exit where status != 0 { throw Failure.audio }
        try await wait("final transcript \(index)", 20) {
            model.canRequest && model.transcript.contains { $0.final && !previous.contains($0.id) }
        }
        try await Task.sleep(for: .milliseconds(500))
        record("audio-transcribed", ["question": index])
    }

    private static func wait(_ label: String, _ seconds: Double, _ condition: () -> Bool) async throws {
        let deadline = ContinuousClock.now + .seconds(seconds)
        while !condition() {
            if ContinuousClock.now >= deadline { throw Failure.timeout(label) }
            try await Task.sleep(for: .milliseconds(15))
        }
    }

    private static func summary(_ answer: LiveGeneration) -> [String: Any] {
        ["answer_characters": answer.response.count, "sources": answer.retrieval?.sources?.count ?? 0,
         "first_visible_ms": answer.metrics?.firstVisibleMs as Any? ?? NSNull(),
         "end_to_end_ms": answer.metrics?.endToEndMs as Any? ?? NSNull()]
    }

    private static func peakRSS() -> Int {
        var usage = rusage()
        getrusage(RUSAGE_SELF, &usage)
        return usage.ru_maxrss
    }

    private static func record(_ event: String, _ fields: [String: Any]) {
        let object = fields.merging(["event": event, "monotonic_s": ProcessInfo.processInfo.systemUptime]) { last, _ in last }
        guard var line = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]) else { return }
        line.append(10)
        FileHandle.standardOutput.write(line)
    }
}
