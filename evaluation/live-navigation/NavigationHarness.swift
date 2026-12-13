import AppKit
import Darwin
import Foundation
import InterviewCopilotCore
import SwiftUI

@MainActor
struct NavigationProbe: NSViewRepresentable {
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
enum NavigationHarness {
    private enum Failure: Error { case timeout(String), check(String), audio }

    static func run(_ model: SessionViewModel) async {
        let env = ProcessInfo.processInfo.environment
        guard let project = env["IC_NAV_PROJECT"], let fixture = env["IC_NAV_DIRECTORY"] else { return }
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
                model.state == .listening && model.selectedQuestion?.status == .completed
            }
            guard let first = model.selectedGeneration, let firstQuestion = model.selectedQuestionID else {
                throw Failure.check("first question/generation")
            }
            try check(first.response.count > 40, "first answer")
            try await wait("first inspection", 15) { model.answerInspection?.generationID == first.id }
            record("first-complete", summary(first))

            try await play(2, directory, model)
            model.requestAnswer()
            try await wait("second streaming", 55) {
                model.state == .generating && model.selectedQuestionID != firstQuestion && !model.response.isEmpty
            }
            guard let second = model.selectedGeneration else { throw Failure.check("second generation") }
            let secondAtClick = second.response.count
            let originalFirstAnswer = first.response
            try await click("live-question-\(firstQuestion)")
            try await wait("row selection", 5) { model.selectedQuestionID == firstQuestion && !model.followLatest }
            try check(model.state == .generating, "second still generating after click")
            try check(model.response == originalFirstAnswer && model.selectedGenerationID == first.id, "first in answer panel")
            try check(model.newerQuestionCount == 1, "newer question indicator")
            try check(model.answerInspection?.generationID == first.id
                      && model.metrics?.endToEndMs == first.metrics?.endToEndMs
                      && model.retrieval?.sources?.map(\.id) == first.retrieval?.sources?.map(\.id),
                      "first generation metadata")
            record("older-row-clicked-during-streaming", ["second_characters_received": secondAtClick,
                                                          "newer_questions": model.newerQuestionCount])

            try await wait("second completes while pinned", 55) { second.status == .completed }
            try check(second.response.count > secondAtClick && model.response == originalFirstAnswer, "separate delta routing")
            record("second-complete-while-pinned", summary(second))

            try await play(3, directory, model)
            try check(model.selectedGenerationID == first.id, "capture while pinned")
            model.requestAnswer()
            try await wait("third completes while pinned", 55) {
                model.state == .listening && model.liveQuestions.count == 3 && model.liveQuestions.last?.status == .completed
            }
            try check(model.selectedGenerationID == first.id && model.newerQuestionCount == 2, "third question does not move selection")
            let thirdQuestion = model.liveQuestions.last?.id
            try await click("return-to-latest")
            try await wait("return button restores latest", 5) {
                model.followLatest && model.selectedQuestionID == thirdQuestion
            }
            guard let third = model.selectedGeneration else { throw Failure.check("third generation") }
            try check(third.id != first.id && third.id != second.id && third.response != originalFirstAnswer, "third in answer panel")
            try await wait("third inspection", 15) { model.answerInspection?.status == "completed" }
            try check(model.answerInspection?.sections.first(where: { $0.id == "Displayed answer" })?.text == third.response,
                      "selected inspection")
            record("latest-button-clicked", summary(third).merging(["question_count": model.liveQuestions.count]) { value, _ in value })

            await model.shutdown()
            try check(model.state == .idle && model.liveQuestions.count == 3 && window?.isVisible == true, "stopped buffer")
            try check(!FileManager.default.fileExists(atPath: directory.appending(path: "history").path), "no SQLite created")
            record("passed", ["sqlite_created": false, "peak_rss_bytes": peakRSS()])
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

    private static func check(_ condition: Bool, _ label: String) throws {
        if !condition { throw Failure.check(label) }
    }

    private static func click(_ id: String) async throws {
        try await wait("rendered button", 5) { NavigationProbe.views.object(forKey: id as NSString)?.window === window }
        guard let view = NavigationProbe.views.object(forKey: id as NSString), let window = view.window else {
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
