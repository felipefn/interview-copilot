import AppKit
import Foundation
import InterviewCopilotCore

@MainActor
enum AppLifecycleHarness {
    private enum Failure: Error { case timeout, missingWindow, quitShortcutUnavailable, unexpectedState }

    static func run(_ model: SessionViewModel) async {
        let env = ProcessInfo.processInfo.environment
        guard let scenario = env["IC_LIFECYCLE_CASE"], let project = env["IC_LIFECYCLE_PROJECT"],
              let directory = env["IC_LIFECYCLE_DIRECTORY"] else { return }
        let folder = URL(fileURLWithPath: directory, isDirectory: true)
        do {
            try await wait("SwiftUI window", 15) { window != nil }
            NSApp.activate()
            model.configuration.project = URL(fileURLWithPath: project, isDirectory: true)
            model.configuration.profile = .ai
            model.configuration.model = .qwen9B
            if let endpoint = env["IC_LIFECYCLE_ENDPOINT"] { model.configuration.endpoint = endpoint }
            model.setHistoryEnabled(true)
            try await start(model)
            try await speak("How does a database index improve query performance?")
            try await wait("transcript final", 20) { model.canRequest && model.transcript.contains { $0.final } }
            mark("capturing", ["window_visible": window?.isVisible == true, "segments": model.transcript.count])

            if scenario == "quit-listening" {
                try quitShortcut()
                return
            }

            try await requestComplete(model)
            mark("answer-preserved", ["complete": model.metrics != nil])

            if scenario == "restart" {
                await model.shutdown()
                guard model.state == .idle, !model.hasSession, window?.isVisible == true else { throw Failure.unexpectedState }
                mark("session-stopped-window-open")
                try await start(model)
                try await speak("What does dependency injection mean?")
                try await wait("second session transcript", 20) { model.canRequest && model.transcript.contains { $0.final } }
                try await requestComplete(model)
                await model.shutdown()
                mark("restarted-and-stopped")
                NSApp.terminate(nil)
                return
            }

            let prior = Set(model.transcript.filter(\.final).map(\.id))
            try await speak("How would you design a mobile synchronization service and recover from conflicts and partial failures?")
            try await wait("second transcript", 20) {
                model.transcript.contains { $0.final && !prior.contains($0.id) }
            }
            model.requestAnswer()
            try await wait("active streaming", 35) { model.state == .generating && !model.response.isEmpty }
            mark("generation-active", ["state": model.state.rawValue])

            switch scenario {
            case "close-window":
                guard let window else { throw Failure.missingWindow }
                mark("closing-last-window", ["visible": window.isVisible])
                window.performClose(nil)
            case "quit-generating":
                try quitShortcut()
            case "backend-crash":
                mark("inject-owned-backend-crash")
                try await wait("backend failure", 20) { model.state == .error && !model.hasSession }
                guard model.failureDiagnostic?.contains("9") == true else { throw Failure.unexpectedState }
                mark("backend-crash-observed", ["detail": model.failureDiagnostic ?? ""])
                try await start(model)
                try await speak("What is a Flutter widget?")
                try await wait("transcript after restart", 20) { model.canRequest && model.transcript.contains { $0.final } }
                try await requestComplete(model)
                await model.shutdown()
                mark("restarted-and-stopped")
                NSApp.terminate(nil)
            case "transport-recovery":
                mark("inject-owned-relay-crash")
                try await wait("recoverable error", 25) {
                    model.state == .listening && model.failureDiagnostic == "lm_stream_interrupted"
                }
                let previous = model.transcript.count
                try await speak("What is the difference between unit testing and integration testing?")
                try await wait("capture while relay down", 20) {
                    model.transcript.count > previous && model.transcript.last?.final == true
                }
                mark("transcript-while-disconnected")
                try await wait("relay restored", 20) {
                    FileManager.default.fileExists(atPath: folder.appending(path: "relay-ready").path)
                }
                try await requestComplete(model)
                mark("same-session-recovery", ["diagnostic_cleared": model.failureDiagnostic == nil])
                await model.shutdown()
                NSApp.terminate(nil)
            default:
                throw Failure.unexpectedState
            }
        } catch {
            mark("fixture-failed", ["state": model.state.rawValue, "detail": model.failureDiagnostic ?? "",
                                    "error": String(describing: error), "user_message": model.error ?? ""])
            await model.shutdown()
            NSApp.terminate(nil)
        }
    }

    private static var window: NSWindow? { NSApp.windows.first { $0.isVisible && $0.title == "Interview Copilot" } }

    private static func quitShortcut() throws {
        guard let key = NSEvent.keyEvent(with: .keyDown, location: .zero, modifierFlags: .command,
                                        timestamp: ProcessInfo.processInfo.systemUptime,
                                        windowNumber: window?.windowNumber ?? 0, context: nil,
                                        characters: "q", charactersIgnoringModifiers: "q",
                                        isARepeat: false, keyCode: 12),
              let menu = NSApp.mainMenu else { throw Failure.quitShortcutUnavailable }
        mark("command-q-dispatch")
        guard menu.performKeyEquivalent(with: key) else { throw Failure.quitShortcutUnavailable }
    }

    private static func start(_ model: SessionViewModel) async throws {
        model.start()
        try await wait("capture ready", 35) {
            model.state == .error || (model.state == .listening && model.diagnostic?.contains("Transcribing") == true)
        }
        guard model.state == .listening else { throw Failure.unexpectedState }
    }

    private static func requestComplete(_ model: SessionViewModel) async throws {
        model.requestAnswer()
        try await wait("answer started", 10) { model.state == .generating }
        try await wait("answer completed", 45) { model.state == .listening && model.metrics != nil && model.error == nil }
    }

    private static func speak(_ text: String) async throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/say")
        process.arguments = ["-v", "Samantha", text]
        let (exit, notify) = AsyncStream<Int32>.makeStream()
        process.terminationHandler = { process in
            notify.yield(process.terminationStatus)
            notify.finish()
        }
        try process.run()
        for await status in exit {
            guard status == 0 else { throw Failure.unexpectedState }
        }
        // Wait for the utterance tail before issuing an answer request.
        try await Task.sleep(for: .milliseconds(1300))
    }

    private static func wait(_ label: String, _ seconds: Double, _ condition: () -> Bool) async throws {
        let deadline = ContinuousClock.now + .seconds(seconds)
        while !condition() {
            if ContinuousClock.now >= deadline {
                mark("fixture-timeout", ["step": label])
                throw Failure.timeout
            }
            try await Task.sleep(for: .milliseconds(20))
        }
    }

    static func mark(_ event: String, _ fields: [String: Any] = [:]) {
        let object = fields.merging(["event": event, "monotonic_s": ProcessInfo.processInfo.systemUptime]) { last, _ in last }
        guard var line = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]) else { return }
        line.append(10)
        FileHandle.standardOutput.write(line)
    }
}
