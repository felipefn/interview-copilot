import Foundation
@testable import InterviewCopilotCore

@MainActor
final class Trace {
    private let file: FileHandle
    private let encoder = JSONEncoder()
    var slot = -1
    var started: Date?
    var pending = Set<String>()

    init(_ url: URL) throws {
        FileManager.default.createFile(atPath: url.path, contents: nil, attributes: [.posixPermissions: 0o600])
        file = try FileHandle(forWritingTo: url)
    }

    func write(_ type: String, _ extra: [String: Any] = [:]) {
        let row = extra.merging(["type": type, "unix_s": Date.now.timeIntervalSince1970, "slot": slot]) { current, _ in current }
        do {
            var data = try JSONSerialization.data(withJSONObject: row, options: [.sortedKeys])
            data.append(10)
            try file.write(contentsOf: data)
        } catch { fatalError("Evaluation trace write failed") }
    }

    func event(_ event: BackendEvent) {
        var row: [String: Any] = ["seq": event.seq]
        if let g = event.generationId { row["generation"] = g }
        if let s = event.segmentId { row["segment"] = s }
        if let r = event.requestId { row["request"] = r }
        switch event.payload {
        case .ready: write("session.ready", row)
        case .started(let context):
            started = .now
            row["profile"] = context.profile
            row["model"] = context.model
            row["strategy"] = context.strategy
            row["audio_source"] = context.audioSource?.id
            write("session.started", row)
        case .stopped(let reason):
            row["reason"] = reason
            write("session.stopped", row)
        case .partial(let value), .final(let value):
            row["audio_timestamp_ms"] = value.timestampMs
            row["utf8_bytes"] = value.text.utf8.count
            write(value.final ? "transcription.final" : "transcription.partial", row)
        case .detected(let value):
            row["segments"] = value.segmentIds
            row["deferred"] = value.deferred
            row["kind"] = value.kind
            write("question.detected", row)
        case .answerStarted(let value):
            row["origin"] = value.origin
            row["segments"] = value.segmentIds
            if let g = event.generationId { pending.insert(g) }
            write("answer.started", row)
        case .retrieval(let value):
            row["strategy"] = value.strategy
            row["fallback"] = value.fallback
            row["professional_used"] = value.professionalRecordsUsed
            row["chunks_used"] = value.chunksUsed
            write("retrieval.completed", row)
        case .metrics(let value):
            if let values = try? JSONSerialization.jsonObject(with: encoder.encode(value)) as? [String: Any] {
                row.merge(values) { current, _ in current }
            }
            write("answer.metrics", row)
        case .completed, .cancelled, .failure:
            if let g = event.generationId { pending.remove(g) }
            switch event.payload {
            case .completed: write("answer.completed", row)
            case .cancelled: write("answer.cancelled", row)
            case .failure(let value):
                row["code"] = value.code
                row["fatal"] = value.fatal
                write("error", row)
            default: break
            }
        default: break
        }
    }
}

@MainActor
final class ObservedBackend: BackendClient {
    let backend = BackendProcessClient()
    let trace: Trace

    init(_ trace: Trace) { self.trace = trace }

    func launch(_ configuration: SessionConfiguration) throws -> AsyncThrowingStream<BackendMessage, any Error> {
        let input = try backend.launch(configuration)
        let (output, writer) = AsyncThrowingStream<BackendMessage, any Error>.makeStream()
        Task {
            do {
                for try await message in input {
                    if case .event(let event) = message { trace.event(event) }
                    writer.yield(message)
                }
                writer.finish()
            } catch { writer.finish(throwing: error) }
        }
        return output
    }
    func send(_ command: BackendCommand) throws {
        trace.write("command", ["command": command.type.rawValue, "request": command.requestId])
        try backend.send(command)
    }
    func shutdown() async { await backend.shutdown() }
}

@main
struct StabilityReplay {
    @MainActor static func main() async throws {
        let arguments = CommandLine.arguments
        guard arguments.count == 6, let seconds = Double(arguments[2]), seconds >= 30,
              let count = Int(arguments[3]), count > 0 else {
            fatalError("usage: replay OUTPUT SECONDS COUNT AUDIO_SOURCE VOICE")
        }
        let output = URL(fileURLWithPath: arguments[1], isDirectory: true)
        let root = URL(fileURLWithPath: FileManager.default.currentDirectoryPath, isDirectory: true)
        let fixture = ProcessInfo.processInfo.environment["IC_STABILITY_FIXTURE"].map { URL(fileURLWithPath: $0) }
            ?? root.appending(path: "evaluation/stability/questions.tsv")
        let questions = try String(contentsOf: fixture, encoding: .utf8)
            .split(whereSeparator: \.isNewline).prefix(count).map { $0.split(separator: "\t", maxSplits: 1).map(String.init) }
        let trace = try Trace(output.appending(path: "events.jsonl"))
        let audio = output.appending(path: "audio")
        try FileManager.default.createDirectory(at: audio, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: audio) }
        let extra = ["followup": "What about the main trade-off?", "active": "And how would you test it?"]
        for (index, row) in questions.enumerated() {
            try await run("/usr/bin/say", ["-v", arguments[5], "-r", "195", "-o", audio.appending(path: "\(index).aiff").path, row[1]])
        }
        for (kind, words) in extra {
            try await run("/usr/bin/say", ["-v", arguments[5], "-r", "215", "-o", audio.appending(path: "\(kind).aiff").path, words])
        }
        let history = SessionHistoryStore(directory: output.appending(path: "history"))
        let model = SessionViewModel(historyStore: history) { _ in ObservedBackend(trace) }
        model.setHistoryEnabled(true)
        model.configuration.project = root
        model.configuration.candidate = root.appending(path: "professional/examples/candidate-fictional.toml")
        model.configuration.jobDescription = root.appending(path: "evaluation/stability/job-fictional.md")
        model.configuration.audioSourceId = arguments[4]
        model.configuration.autoQuestion = true
        trace.write("driver.launch", ["pid": ProcessInfo.processInfo.processIdentifier, "duration_s": seconds,
                                      "slots": questions.count, "source": arguments[4], "voice": arguments[5]])
        model.start()
        do {
            try await until(35) { model.state == .error || (model.state == .listening && model.diagnostic?.contains("Transcribing") == true) }
            guard model.state == .listening else { throw ReplayError.session }
            let start = ContinuousClock.now
            trace.write("windows.begin")
            for (index, row) in questions.enumerated() {
                let scheduled = start + .seconds(seconds * Double(index) / Double(questions.count))
                try await ContinuousClock().sleep(until: scheduled)
                guard model.hasSession, model.state != .error else { throw ReplayError.session }
                trace.slot = index
                trace.write("clip.begin", ["kind": row[0], "clip": "primary", "active": !trace.pending.isEmpty])
                try await run("/usr/bin/afplay", [audio.appending(path: "\(index).aiff").path])
                trace.write("clip.end", ["kind": row[0], "clip": "primary"])
                if row[0] == "cancel" || extra[row[0]] != nil {
                    if row[0] == "followup" {
                        try? await until(20) { model.state == .listening }
                        try await Task.sleep(for: .milliseconds(500))
                    } else {
                        try? await until(8) { model.canCancel && !model.response.isEmpty }
                    }
                    if row[0] == "cancel" {
                        trace.write("scenario.cancel", ["active": model.canCancel])
                        model.cancelAnswer()
                        model.cancelAnswer()
                    } else {
                        trace.write("clip.begin", ["kind": row[0], "clip": "extra", "active": !trace.pending.isEmpty])
                        try await run("/usr/bin/afplay", [audio.appending(path: row[0] + ".aiff").path])
                        trace.write("clip.end", ["kind": row[0], "clip": "extra"])
                    }
                }
            }
            try await ContinuousClock().sleep(until: start + .seconds(seconds))
            trace.write("windows.end")
        } catch {
            trace.write("driver.error", ["state": model.state.rawValue, "error": String(describing: error)])
            await model.shutdown()
            throw error
        }
        await model.shutdown()
        trace.write("driver.stopped", ["history_error": model.historyIssue != nil, "state": model.state.rawValue,
                                      "session_error": model.error ?? "", "ui_segments": model.transcript.count,
                                      "ui_transcript_bytes": model.transcript.reduce(0) { $0 + $1.text.utf8.count }])
        if let session = try await history.sessions().first, let detail = try await history.detail(session.id) {
            trace.write("history.summary", ["questions": detail.questions.count, "generations": detail.generations.count,
                                            "cancelled": detail.cancelledCount, "status": session.status.rawValue])
        }
    }

    enum ReplayError: Error { case timeout, session, command(Int32) }

    @MainActor static func until(_ seconds: Double, _ condition: () -> Bool) async throws {
        let end = ContinuousClock.now + .seconds(seconds)
        while !condition() {
            guard ContinuousClock.now < end else { throw ReplayError.timeout }
            try await Task.sleep(for: .milliseconds(25))
        }
    }

    @MainActor static func run(_ executable: String, _ args: [String]) async throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: executable)
        process.arguments = args
        let (exit, notify) = AsyncStream<Int32>.makeStream()
        process.terminationHandler = { process in
            notify.yield(process.terminationStatus)
            notify.finish()
        }
        try process.run()
        for await status in exit {
            guard status == 0 else { throw ReplayError.command(status) }
        }
    }
}
