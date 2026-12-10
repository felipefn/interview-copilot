import Foundation
import Testing
@testable import InterviewCopilotCore

private let started = Date(timeIntervalSince1970: 1_800_000_000)
private let rating = HumanFeedback(technicalAccuracy: 5, spokenNaturalness: 3, relevance: 4, completeness: 2,
                                   notes: "Explain the\ntrade-off.")
private let first = HistoryQuestion(id: "question-private-id", original: "When would you use async io?", kind: "direct question")

private func directory() -> URL {
    FileManager.default.temporaryDirectory.appending(path: "ic-history-test-\(UUID().uuidString)")
}

private func session(_ id: String, start: Date = started, profile: String = "mobile") -> HistorySession {
    let mobile = profile == "mobile"
    return HistorySession(id: id, startedAt: start, endedAt: nil, profile: profile,
                          selectedModel: mobile ? "qwen3.5-9b-mlx" : "qwen/qwen3.8-27b",
                          model: "running-\(profile)", answerStyle: .natural, strategy: mobile ? "bm25" : "hybrid",
                          status: .active)
}

private func generation(_ id: String, status: HistoryGeneration.Status, text: String = "Use structured concurrency.",
                        latency: Double = 200) -> HistoryGeneration {
    var answer = HistoryGeneration(id: id, questionId: first.id, startedAt: started.addingTimeInterval(1),
                                   origin: "automatic")
    answer.status = status
    answer.endedAt = status == .streaming ? nil : started.addingTimeInterval(3)
    answer.interpreted = "When would you use asyncio?"
    answer.intents = ["explanation", "trade-offs"]
    answer.response = text
    answer.retrieval = HistoryRetrieval(.init(strategy: "bm25", fallback: false, chunksRetrieved: 1, chunksUsed: 1,
                                             professionalRecordsRetrieved: 2, professionalRecordsUsed: 1,
                                             sources: [.init(chunkId: "private-chunk-id", title: "Python asyncio",
                                                             section: "Tasks", category: "ai", used: true)]))
    answer.metrics = .init(technicalRetrievalMs: 1, professionalRetrievalMs: 2, contextMs: 3, firstVisibleMs: 40,
                           generationMs: 180, endToEndMs: latency, questionUnderstandingMs: 1,
                           citedSourceIds: ["private-chunk-id"])
    return answer
}

private func populate(_ store: SessionHistoryStore, id: String, finish: Bool, start: Date = started,
                      profile: String = "mobile") async throws {
    try await store.write(.start(session(id, start: start, profile: profile)), sessionId: id, at: start)
    try await store.write(.generation(generation("generation-private-id", status: .completed), question: first),
                          sessionId: id, at: start.addingTimeInterval(3))
    try await store.write(.generation(generation("g2", status: .cancelled, text: "Partial response")), sessionId: id,
                          at: start.addingTimeInterval(5))
    try await store.write(.generation(generation("g3", status: finish ? .completed : .streaming, latency: 400)),
                          sessionId: id, at: start.addingTimeInterval(7))
    if finish {
        try await store.write(.finish(.completed, generation: nil, question: nil), sessionId: id,
                              at: start.addingTimeInterval(8))
    }
}

@Test func unopenedHistoryDoesNotCreateStorage() async throws {
    let path = directory()
    let store = SessionHistoryStore(directory: path)
    #expect(try await store.sessions().isEmpty)
    #expect(try await store.detail("missing") == nil)
    try await store.deleteAll()
    #expect(!FileManager.default.fileExists(atPath: path.path))
}

@Test func historyPersistsAndRecoversCommittedPartialAnswers() async throws {
    let path = directory()
    defer { try? FileManager.default.removeItem(at: path) }
    func recordBeforeExit() async throws {
        let store = SessionHistoryStore(directory: path)
        try await populate(store, id: "interrupted", finish: false)
        #expect(try await store.sessions().isEmpty)
        await #expect(throws: HistoryError.activeSession) { try await store.deleteAll() }
        await #expect(throws: HistoryError.unavailable) {
            _ = try await SessionHistoryStore(directory: path).sessions()
        }
    }
    try await recordBeforeExit()
    let reopened = SessionHistoryStore(directory: path)
    let session = try #require(try await reopened.detail("interrupted"))
    #expect(session.session.status == .interrupted)
    #expect(session.session.endedAt == started.addingTimeInterval(7))
    #expect(session.session.duration == 7)
    #expect(session.generations.map(\.status) == [.completed, .cancelled, .interrupted])
    #expect(session.generations[1].response == "Partial response")
    #expect(session.generations[2].response == "Use structured concurrency.")
    #expect(session.questions.count == 1)
    #expect(session.medianLatencyMs == 200)
    #expect(session.cancelledCount == 1)
    let files = FileManager.default
    #expect(try files.attributesOfItem(atPath: path.path)[.posixPermissions] as? Int == 0o700)
    #expect(try files.attributesOfItem(atPath: path.appending(path: "sessions.sqlite3").path)[.posixPermissions] as? Int == 0o600)
    #expect(try Set(files.contentsOfDirectory(atPath: path.path)) == [".lock", "sessions.sqlite3"])
}

@Test func searchesOriginalAndInterpretedQuestionsAndFiltersMetadata() async throws {
    let path = directory()
    defer { try? FileManager.default.removeItem(at: path) }
    let store = SessionHistoryStore(directory: path)
    try await populate(store, id: "mobile", finish: true)
    try await populate(store, id: "ai", finish: true, start: started.addingTimeInterval(100), profile: "ai")
    #expect(try await store.sessions().map(\.id) == ["ai", "mobile"])
    var filter = HistoryFilter()
    filter.question = "ASYNCIO"
    filter.profile = "ai"
    filter.model = "qwen/qwen3.8-27b"
    filter.from = started.addingTimeInterval(50)
    filter.until = started.addingTimeInterval(101)
    #expect(try await store.sessions(matching: filter).map(\.id) == ["ai"])
    filter.question = "async io"
    #expect(try await store.sessions(matching: filter).count == 1)
    filter.model = "qwen3.5-9b-mlx"
    #expect(try await store.sessions(matching: filter).isEmpty)
    filter.model = nil
    filter.question = "missing wording"
    #expect(try await store.sessions(matching: filter).isEmpty)
    filter.question = ""
    filter.until = started.addingTimeInterval(100)
    #expect(try await store.sessions(matching: filter).isEmpty)
}

@Test func feedbackIsPerAnswerAndDeletionCascades() async throws {
    let path = directory()
    defer { try? FileManager.default.removeItem(at: path) }
    let store = SessionHistoryStore(directory: path)
    try await populate(store, id: "one", finish: true)
    try await populate(store, id: "two", finish: true)
    let invalid = HumanFeedback(technicalAccuracy: 0, spokenNaturalness: 5, relevance: 5, completeness: 5, notes: nil)
    await #expect(throws: HistoryError.invalidFeedback) {
        try await store.saveFeedback(invalid, sessionId: "one", generationId: "generation-private-id")
    }
    try await store.saveFeedback(rating, sessionId: "one", generationId: "generation-private-id")
    let detail = try #require(try await store.detail("one"))
    #expect(detail.generations[0].feedback == rating)
    #expect(detail.generations[1...].allSatisfy { $0.feedback == nil })
    #expect(detail.medianLatencyMs == 300)
    #expect(try await store.detail("two")?.generations.first?.feedback == nil)
    try await store.delete("one")
    #expect(try await store.detail("one") == nil)
    #expect(try await store.sessions().map(\.id) == ["two"])
    await #expect(throws: HistoryError.notFound) {
        try await store.saveFeedback(rating, sessionId: "one", generationId: "generation-private-id")
    }
    try await store.deleteAll()
    #expect(try await store.sessions().isEmpty)
    // Foreign-key cascades permit old IDs to be written again without orphaned ratings.
    try await populate(store, id: "one", finish: true)
    #expect(try await store.detail("one")?.generations.first?.feedback == nil)
}

@Test func exportsMarkdownAndJSONLinesWithOptionalAnonymization() async throws {
    let path = directory()
    defer { try? FileManager.default.removeItem(at: path) }
    let store = SessionHistoryStore(directory: path)
    try await populate(store, id: "session-private-id", finish: true)
    try await store.saveFeedback(rating, sessionId: "session-private-id", generationId: "generation-private-id")
    let detail = try #require(try await store.detail("session-private-id"))
    let standard = String(decoding: try HistoryExport.make(detail, format: .markdown, anonymized: false), as: UTF8.self)
    #expect(standard.contains("session-private-id"))
    #expect(standard.contains("generation-private-id"))
    #expect(standard.contains("300.00 ms"))
    #expect(standard.contains("Technical accuracy: 5/5"))
    #expect(standard.contains("Use structured concurrency."))
    #expect(standard.contains("cited, support unverified"))
    let anonymousMarkdown = String(decoding: try HistoryExport.make(detail, format: .markdown, anonymized: true), as: UTF8.self)
    #expect(!anonymousMarkdown.contains("private-id"))
    #expect(anonymousMarkdown.contains("Review free text"))
    #expect(anonymousMarkdown.contains("Python asyncio"))
    #expect(anonymousMarkdown.contains("Explain the\ntrade-off."))

    let url = path.appending(path: "review.interview-session.jsonl")
    try HistoryExport.write(detail, format: .jsonl, anonymized: true, to: url)
    let content = try String(contentsOf: url, encoding: .utf8)
    #expect(!content.contains("private-id"))
    #expect(!content.contains("private-chunk-id"))
    #expect(!content.contains("startedAt"))
    #expect(!content.contains("professionalRecords"))
    #expect(content.hasSuffix("\n"))
    let records = try content.split(separator: "\n").map {
        try #require(JSONSerialization.jsonObject(with: Data($0.utf8)) as? [String: Any])
    }
    #expect(records.map { $0["type"] as? String } == ["session", "question"])
    let question = try #require(records.last?["payload"] as? [String: Any])
    let answers = try #require(question["generations"] as? [[String: Any]])
    #expect(answers.count == 3)
    #expect(answers[0]["interpreted"] as? String == "When would you use asyncio?")
    #expect((answers[0]["feedback"] as? [String: Any])?["notes"] as? String == rating.notes)
    #expect(try FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? Int == 0o600)
}
