import Foundation
import Testing
@testable import InterviewCopilotCore

@Test(.enabled(if: ProcessInfo.processInfo.environment["IC_MACOS_LIVE_VALIDATION"] == "1"))
@MainActor
func qwen9BPracticeWithSystemAudio() async throws {
    let temporary = FileManager.default.temporaryDirectory.appending(path: "ic-practice-\(UUID().uuidString).aiff")
    let historyDirectory = FileManager.default.temporaryDirectory.appending(path: "ic-live-history-\(UUID().uuidString)")
    defer { try? FileManager.default.removeItem(at: temporary) }
    defer { try? FileManager.default.removeItem(at: historyDirectory) }
    try await localCommand("/usr/bin/say", [
        "-v", "Samantha", "-o", temporary.path, "How does a database index improve query performance?",
    ])
    let history = SessionHistoryStore(directory: historyDirectory)
    let model = SessionViewModel(historyStore: history) { _ in BackendProcessClient() }
    model.setHistoryEnabled(true)
    model.configuration.profile = .ai
    model.configuration.model = .qwen9B
    model.configuration.autoQuestion = true
    model.configuration.inspectAnswers = true

    model.start()
    do {
        try await waitUntil("capture ready", timeout: .seconds(25)) {
            model.error != nil || (model.state == .listening && model.diagnostic?.contains("Transcribing system audio") == true)
        }
        try #require(model.error == nil, "Start failed: \(model.error ?? "") \(model.diagnostic ?? "")")
        try await Task.sleep(for: .milliseconds(500))
        try await localCommand("/usr/bin/afplay", [temporary.path])
        try await waitUntil("automatic first delta", timeout: .seconds(35)) {
            model.error != nil || (model.state == .generating && !model.response.isEmpty)
        }
        try #require(model.error == nil, "Generation failed: \(model.error ?? "") \(model.diagnostic ?? "")")
        #expect(model.transcript.contains { $0.final })
        #expect(model.latestQuestion != nil)
        model.cancelAnswer()
        try await waitUntil("cancel automatic answer") { model.state == .listening }
        #expect(model.responseCancelled)

        model.requestAnswer()
        try await waitUntil("manual answer completed", timeout: .seconds(45)) {
            model.error != nil || (model.state == .listening && model.metrics != nil)
        }
        try #require(model.error == nil, "Generation failed: \(model.error ?? "") \(model.diagnostic ?? "")")
        #expect(model.response.count > 40)
        #expect(model.retrieval?.strategy == "bm25")
        let sources = model.retrieval?.sources ?? []
        #expect(!sources.isEmpty, """
            Manual question: \(model.answerQuestion?.original ?? "")
            Automatic question: \(model.latestQuestion?.original ?? "")
            Transcript: \(model.transcript.map(\.text))
            Chunk count: \(model.retrieval?.chunksRetrieved ?? 0)
            """)
        try await waitUntil("completed inspection") { model.answerInspection?.status == "completed" }
        #expect(model.answerInspection?.sections.first(where: { $0.id == "Displayed answer" })?.text == model.response)
        let timing = try #require(model.metrics)
        print("Live audio · \(model.activeModel ?? "") · \(model.transcript.count) segment(s) · "
              + "\(model.retrieval?.sources?.count ?? 0) sources · first visible \(timing.firstVisibleMs ?? 0) ms "
              + "· end to end \(timing.endToEndMs) ms")
    } catch {
        let diagnostic = model.diagnostic ?? "none"
        print("Live audio failure · state \(model.state.rawValue) · diagnostic \(diagnostic)")
        await model.shutdown()
        throw error
    }
    await model.shutdown()
    #expect(model.state == .idle)
    #expect(!model.hasSession)
    let saved = try #require(try await history.sessions().first)
    let archive = try #require(try await history.detail(saved.id))
    #expect(archive.generations.map(\.status) == [.cancelled, .completed])
    #expect(archive.generations.last?.intents.isEmpty == false)
    #expect(archive.generations.last?.response == model.response)
    #expect(archive.generations.last?.retrieval?.sources?.isEmpty == false)
}

@MainActor
private func localCommand(_ tool: String, _ arguments: [String]) async throws {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: tool)
    process.arguments = arguments
    let (statuses, continuation) = AsyncStream<Int32>.makeStream()
    process.terminationHandler = { process in
        continuation.yield(process.terminationStatus)
        continuation.finish()
    }
    try process.run()
    for await status in statuses {
        if status != 0 { throw BackendLaunchError.exited(status) }
    }
}
