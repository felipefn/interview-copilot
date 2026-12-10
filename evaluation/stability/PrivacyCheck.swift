import Foundation
@testable import InterviewCopilotCore

@main
struct PrivacyCheck {
    @MainActor static func main() async throws {
        guard CommandLine.arguments.count == 2 else { fatalError("usage: privacy-check TEMP_DIRECTORY") }
        let directory = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
        let store = SessionHistoryStore(directory: directory)
        let model = SessionViewModel(historyStore: store) { _ in DemoBackendClient() }
        model.configuration.demo = true
        model.configuration.autoQuestion = true

        try await practice(model)
        precondition(!FileManager.default.fileExists(atPath: directory.path))
        model.setHistoryEnabled(true)
        try await practice(model)
        let sessions = try await store.sessions()
        precondition(sessions.count == 1)
        let recorded = sessions[0]
        if let detail = try await store.detail(recorded.id) {
            let marker = "stability-private-" + UUID().uuidString
            let generation = try require(detail.generations.first)
            try await store.saveFeedback(.init(technicalAccuracy: 5, spokenNaturalness: 4, relevance: 3, completeness: 2,
                                               notes: marker), sessionId: recorded.id, generationId: generation.id)
            let snapshot = try await require(store.detail(recorded.id))
            let secret = ProcessInfo.processInfo.environment["IC_LMSTUDIO_API_KEY"] ?? ""
            for format in HistoryExport.Format.allCases {
                for anonymous in [false, true] {
                    let bytes = try HistoryExport.make(snapshot, format: format, anonymized: anonymous)
                    let text = String(decoding: bytes, as: UTF8.self)
                    precondition(text.contains(marker))
                    precondition(!text.contains("IC_LMSTUDIO_API_KEY") && (secret.isEmpty || !text.contains(secret)))
                }
            }

            model.setHistoryEnabled(false)
            try await practice(model)
            let afterOptOut = try await store.sessions()
            precondition(afterOptOut.count == 1 && afterOptOut[0].id == recorded.id)
            try await store.delete(recorded.id)
            let afterDelete = try await store.sessions()
            precondition(afterDelete.isEmpty)
            let file = directory.appending(path: "sessions.sqlite3")
            let bytes = try Data(contentsOf: file)
            precondition(bytes.range(of: Data(marker.utf8)) == nil)
            print("PASS default-off/no database; opt-out/reused view model; credential-free fixture exports; deletion and note marker absent in main SQLite file")
        } else {
            throw Check.failed
        }
    }

    @MainActor private static func practice(_ model: SessionViewModel) async throws {
        model.start()
        let deadline = ContinuousClock.now + .seconds(8)
        while model.metrics == nil {
            if ContinuousClock.now >= deadline { await model.shutdown(); throw Check.failed }
            try await Task.sleep(for: .milliseconds(50))
        }
        await model.shutdown()
        precondition(model.state == .idle)
    }

    private static func require<T>(_ value: T?) throws -> T {
        guard let value else { throw Check.failed }
        return value
    }

    private enum Check: Error { case failed }
}
