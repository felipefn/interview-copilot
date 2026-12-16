import AppKit
import Darwin
import Foundation
import InterviewCopilotCore
import SwiftUI

@MainActor
struct TranslationProbeView: NSViewRepresentable {
    let id: String
    static let views = NSMapTable<NSString, NSView>.strongToWeakObjects()

    func makeNSView(context: Context) -> NSView { ProbeView() }
    func updateNSView(_ view: NSView, context: Context) { Self.views.setObject(view, forKey: id as NSString) }

    private final class ProbeView: NSView {
        override func hitTest(_ point: NSPoint) -> NSView? { nil }
    }
}

@MainActor
private final class SimulatedTranslation: LocalTranslationService {
    func availability(for target: TranslationTarget) async -> TranslationAvailability { .installed }
    func translate(_ segments: [String], to target: TranslationTarget) async throws -> [String] {
        try await Task.sleep(for: .milliseconds(350))
        return segments.map { "Simulação: " + $0 }
    }
    func cancel() {}
}

@MainActor
enum TranslationHarness {
    private enum Failure: Error { case check(String), timeout(String) }

    private static let simulated = ProcessInfo.processInfo.environment["IC_TR_SIMULATED"] == "1"
    static var service: any LocalTranslationService {
        if simulated { return SimulatedTranslation() }
        return AppleLocalTranslationService()
    }

    static func run(_ model: SessionViewModel) async {
        let environment = ProcessInfo.processInfo.environment
        guard let project = environment["IC_TR_PROJECT"], let fixture = environment["IC_TR_DIRECTORY"] else { return }
        let directory = URL(fileURLWithPath: fixture)
        do {
            try await wait("main window", 15) { NSApp.windows.contains { $0.isVisible && $0.title == "Interview Copilot" } }
            NSApp.activate()
            model.configuration.project = URL(fileURLWithPath: project, isDirectory: true)
            model.configuration.profile = .ai
            model.configuration.model = .qwen9B
            model.configuration.translation.enabled = true
            await model.refreshTranslationResources()
            record("window-ready", ["translation": simulated ? "simulated" : "native",
                                    "resources": String(describing: model.translationAvailability), "peak_rss_bytes": peakRSS()])
            try check(model.translationAvailability == .installed, "resources ready")
            model.start()
            try await wait("capture ready", 35) {
                model.state == .error || (model.state == .listening && model.diagnostic?.contains("Transcribing") == true)
            }
            try check(model.state == .listening, "capture")

            var firstID: String?
            var firstPortuguese: String?
            for (file, cue) in [("index", "index"), ("payment", "payment")] {
                let prior = Set(model.transcript.filter(\.final).map(\.id))
                try await play(file, in: directory)
                try await wait("synthetic question", 24) {
                    model.canRequest && model.transcript.contains { $0.final && !prior.contains($0.id) &&
                        $0.text.localizedCaseInsensitiveContains(cue) }
                }
                try await Task.sleep(for: .milliseconds(500))
                model.requestAnswer()
                try await wait("English content", 35) { model.state == .generating && !model.response.isEmpty }
                try await wait("English view mounted", 5) { visible("selected-live-answer") }
                try await wait("translation pair complete", 70) {
                    model.selectedGeneration?.status == .completed &&
                        model.translationState(for: .question).text != nil && model.translationState(for: .answer).text != nil
                }
                guard let translation = model.translationState(for: .answer).text,
                      case .ready(_, let questionMs) = model.translationState(for: .question),
                      case .ready(_, let answerMs) = model.translationState(for: .answer),
                      let metrics = model.metrics else { throw Failure.check("metrics") }
                try check(translation != model.response, "English and Portuguese differ")
                try await wait("translation views mounted", 5) {
                    visible("live-translation-question") && visible("live-translation-answer")
                }
                if firstID == nil {
                    firstID = model.selectedQuestionID
                    firstPortuguese = translation
                }
                record("answer", ["question": file, "question_translation_ms": questionMs,
                                  "answer_translation_ms": answerMs, "first_english_ms": metrics.firstVisibleMs ?? 0,
                                  "generation_ms": metrics.generationMs ?? 0, "end_to_end_ms": metrics.endToEndMs])
            }

            guard let firstID else { throw Failure.check("first question") }
            model.selectQuestion(firstID)
            try check(model.translationState(for: .answer).text == firstPortuguese && !model.followLatest, "versioned navigation")
            try await click("toggle-live-translations")
            try await wait("translation hidden", 5) { !visible("live-translation-answer") && visible("selected-live-answer") }
            try await click("toggle-live-translations")
            try await wait("translation shown", 5) { visible("live-translation-answer") }
            model.returnToLatest()
            try check(model.followLatest && model.selectedQuestionID != firstID, "follow latest")

            await model.shutdown()
            try check(model.translationState(for: .answer).text != nil && !model.response.isEmpty, "translations retained after Stop")
            try check(!FileManager.default.fileExists(atPath: directory.appending(path: "history").path), "no history created")
            record("passed", ["questions": 2, "sqlite_created": false, "peak_rss_bytes": peakRSS()])
            model.releaseTranslations()
            exit(EXIT_SUCCESS)
        } catch {
            record("failed", ["check": String(describing: error), "state": model.state.rawValue,
                              "diagnostic_code": model.failureDiagnostic ?? ""])
            await model.shutdown()
            model.releaseTranslations()
            exit(EXIT_FAILURE)
        }
    }

    private static func visible(_ id: String) -> Bool {
        TranslationProbeView.views.object(forKey: id as NSString)?.window?.isVisible == true
    }

    private static func click(_ id: String) async throws {
        try await wait("button", 5) { visible(id) }
        guard let view = TranslationProbeView.views.object(forKey: id as NSString),
              let window = view.window else { throw Failure.check("button anchor") }
        let point = view.convert(NSPoint(x: view.bounds.midX, y: view.bounds.midY), to: nil)
        for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
            guard let event = NSEvent.mouseEvent(with: type, location: point, modifierFlags: [],
                                                timestamp: ProcessInfo.processInfo.systemUptime,
                                                windowNumber: window.windowNumber, context: nil,
                                                eventNumber: 1, clickCount: 1, pressure: type == .leftMouseDown ? 1 : 0) else {
                throw Failure.check("mouse event")
            }
            NSApp.postEvent(event, atStart: false)
        }
    }

    private static func play(_ label: String, in directory: URL) async throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/afplay")
        process.arguments = [directory.appending(path: "\(label).aiff").path]
        let (exit, notify) = AsyncStream<Int32>.makeStream()
        process.terminationHandler = { process in
            notify.yield(process.terminationStatus)
            notify.finish()
        }
        try process.run()
        for await status in exit where status != 0 { throw Failure.check("synthetic audio") }
    }

    private static func wait(_ label: String, _ seconds: Double, _ condition: () -> Bool) async throws {
        let deadline = ContinuousClock.now + .seconds(seconds)
        while !condition() {
            if ContinuousClock.now >= deadline { throw Failure.timeout(label) }
            try await Task.sleep(for: .milliseconds(20))
        }
    }

    private static func check(_ condition: Bool, _ label: String) throws {
        if !condition { throw Failure.check(label) }
    }

    private static func peakRSS() -> Int {
        var usage = rusage()
        getrusage(RUSAGE_SELF, &usage)
        return usage.ru_maxrss
    }

    private static func record(_ event: String, _ fields: [String: Any] = [:]) {
        let object = fields.merging(["event": event, "monotonic_s": ProcessInfo.processInfo.systemUptime]) { last, _ in last }
        guard var line = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]) else { return }
        line.append(10)
        FileHandle.standardOutput.write(line)
    }
}
