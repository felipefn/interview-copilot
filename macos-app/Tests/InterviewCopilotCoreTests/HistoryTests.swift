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
        await #expect(throws: HistoryError.activeSession) { try await store.delete("interrupted") }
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

private let sqlite = URL(fileURLWithPath: "/usr/bin/sqlite3")
private let databaseName = "sessions.sqlite3"

private func historyFile(_ directory: URL, suffix: String = "") -> URL {
    directory.appending(path: databaseName + suffix)
}

private func containsMarker(_ marker: String, in file: URL) throws -> Bool {
    guard FileManager.default.fileExists(atPath: file.path) else { return false }
    return try Data(contentsOf: file).range(of: Data(marker.utf8)) != nil
}

private func checkDatabase(_ path: URL, sessions: Int, questions: Int, generations: Int) async throws {
    let result = try await DiagnosticCommand.run(sqlite, [
        "-batch", "-bail", "-readonly", databaseName,
        """
        PRAGMA journal_mode; PRAGMA integrity_check; PRAGMA foreign_key_check;
        SELECT count(*) FROM sessions; SELECT count(*) FROM questions; SELECT count(*) FROM generations;
        """,
    ], in: path)
    #expect(result.status == 0)
    #expect(String(decoding: result.data, as: UTF8.self) == "delete\nok\n\(sessions)\n\(questions)\n\(generations)\n")
}

private func recordMarkedSession(
    _ store: SessionHistoryStore, id: String, marker: String, finish: Bool = true
) async throws {
    let question = HistoryQuestion(id: first.id, original: marker + "-question", kind: nil)
    // SQLite can split a marker between a record and its overflow page.
    // Keep two adjacent copies so the raw-file precondition finds a full marker.
    let responseMarker = marker + "-response "
    var answer = generation("gen", status: finish ? .completed : .streaming,
                            text: responseMarker + responseMarker + String(repeating: "f", count: 40_000))
    answer.interpreted = marker + "-interpreted"
    try await store.write(.start(session(id)), sessionId: id, at: started)
    try await store.write(.generation(answer, question: question), sessionId: id, at: started.addingTimeInterval(4))
    if finish {
        try await store.write(.finish(.completed, generation: nil, question: nil), sessionId: id,
                              at: started.addingTimeInterval(5))
        let feedbackMarker = marker + "-feedback "
        let feedback = HumanFeedback(technicalAccuracy: 5, spokenNaturalness: 3, relevance: 4, completeness: 2,
                                     notes: feedbackMarker + feedbackMarker)
        try await store.saveFeedback(feedback, sessionId: id, generationId: answer.id)
    }
}

@Test func deletionScrubsFictionalPayloadsFromControlledSQLiteFilesAndPreservesOtherData() async throws {
    let root = directory()
    defer { try? FileManager.default.removeItem(at: root) }
    try FileManager.default.createDirectory(at: root, withIntermediateDirectories: false)
    let unrelated = ["preferences", "fictional-resume.md", "technical-knowledge.md"]
    for file in unrelated { try Data(file.utf8).write(to: root.appending(path: file)) }

    let path = root.appending(path: "History")
    let store = SessionHistoryStore(directory: path)
    let first = "FICTITIOUS_REMOVED_ALPHA_58F7"
    let second = "FICTITIOUS_REMOVED_BETA_970C"
    async let alpha: Void = recordMarkedSession(store, id: "alpha", marker: first)
    async let beta: Void = recordMarkedSession(store, id: "beta", marker: second)
    _ = try await (alpha, beta)
    for field in ["question", "response", "interpreted", "feedback"] {
        #expect(try containsMarker(first + "-" + field, in: historyFile(path)))
        #expect(try containsMarker(second + "-" + field, in: historyFile(path)))
    }
    let preserved = try #require(try await store.detail("beta"))
    try await store.delete("alpha")
    #expect(try await store.detail("alpha") == nil)
    let remaining = try #require(try await store.detail("beta"))
    #expect(try HistoryExport.make(remaining, format: .markdown, anonymized: false) ==
        HistoryExport.make(preserved, format: .markdown, anonymized: false))
    #expect(try !containsMarker(first, in: historyFile(path)))
    #expect(try containsMarker(second, in: historyFile(path)))
    try await checkDatabase(path, sessions: 1, questions: 1, generations: 1)

    try await store.deleteAll()
    #expect(try await store.sessions().isEmpty)
    #expect(try !containsMarker(first, in: historyFile(path)))
    #expect(try !containsMarker(second, in: historyFile(path)))
    #expect(try Set(FileManager.default.contentsOfDirectory(atPath: path.path)) == [".lock", databaseName])
    try await checkDatabase(path, sessions: 0, questions: 0, generations: 0)
    for file in unrelated { #expect(try Data(contentsOf: root.appending(path: file)) == Data(file.utf8)) }
    try await recordMarkedSession(store, id: "alpha", marker: "FICTITIOUS_NEW")
    try await checkDatabase(path, sessions: 1, questions: 1, generations: 1)
}

private func startSQLite(_ path: URL, script: String) async throws -> (Process, Pipe) {
    let process = Process()
    let stdin = Pipe()
    process.executableURL = sqlite
    process.arguments = ["-batch", "-bail", databaseName]
    process.currentDirectoryURL = path
    process.standardInput = stdin
    process.standardOutput = FileHandle.nullDevice
    process.standardError = FileHandle.nullDevice
    try process.run()
    do {
        try stdin.fileHandleForWriting.write(contentsOf: Data((script + "\n.once fixture-ready\nSELECT 'ready';\n").utf8))
        let ready = path.appending(path: "fixture-ready")
        let deadline = ContinuousClock.now + .seconds(4)
        while process.isRunning, ContinuousClock.now < deadline {
            if (try? String(contentsOf: ready, encoding: .utf8)) == "ready\n" {
                try FileManager.default.removeItem(at: ready)
                return (process, stdin)
            }
            try await Task.sleep(for: .milliseconds(20))
        }
        throw WaitError.expired("SQLite fixture ready")
    } catch {
        killFixture(process)
        throw error
    }
}

private func killFixture(_ process: Process) {
    if process.isRunning { kill(process.processIdentifier, SIGKILL) }
    process.waitUntilExit()
}

@Test(arguments: [false, true])
func rollbackJournalIsPrivateAndRecoveryPreservesCommittedState(hot: Bool) async throws {
    let path = directory()
    defer { try? FileManager.default.removeItem(at: path) }
    let marker = "FICTITIOUS_CRASH_JOURNAL_D625"
    func recordBeforeCrash() async throws {
        let store = SessionHistoryStore(directory: path)
        try await recordMarkedSession(store, id: "crash", marker: marker, finish: !hot)
    }
    try await recordBeforeCrash()

    let mutation = hot ? "UPDATE generations SET payload = zeroblob(131072);" :
                         "UPDATE questions SET original = 'FICTITIOUS_UNCOMMITTED';"
    let (writer, input) = try await startSQLite(path, script: """
        PRAGMA synchronous = FULL;
        PRAGMA cache_size = 3;
        PRAGMA cache_spill = 1;
        BEGIN IMMEDIATE;
        \(mutation)
        """)
    defer { killFixture(writer) }
    let journal = historyFile(path, suffix: "-journal")
    #expect(try containsMarker(marker, in: journal))
    #expect(try permissions(journal) == 0o600)
    let header = try Data(contentsOf: journal).prefix(8)
    #expect(header == Data(hot ? [0xd9, 0xd5, 0x05, 0xf9, 0x20, 0xa1, 0x63, 0xd7] : [UInt8](repeating: 0, count: 8)))
    killFixture(writer)
    try input.fileHandleForWriting.close()
    #expect(writer.terminationReason == .uncaughtSignal)
    #expect(try containsMarker(marker, in: journal))

    let store = SessionHistoryStore(directory: path)
    let recovered = try #require(try await store.detail("crash"))
    #expect(recovered.session.status == (hot ? .interrupted : .completed))
    #expect(recovered.generations.map(\.status) == [hot ? .interrupted : .completed])
    #expect(recovered.generations.first?.response.hasPrefix(marker) == true)
    #expect(recovered.questions.first?.original == marker + "-question")
    #expect(!FileManager.default.fileExists(atPath: journal.path))
    try await checkDatabase(path, sessions: 1, questions: 1, generations: 1)
    try await store.deleteAll()
    #expect(try !containsMarker(marker, in: historyFile(path)))
    try await checkDatabase(path, sessions: 0, questions: 0, generations: 0)
}

@Test func previousWALIsProtectedAndCheckpointedBySQLiteWithoutLosingCommittedRows() async throws {
    let path = directory()
    defer { try? FileManager.default.removeItem(at: path) }
    func seed() async throws {
        try await recordMarkedSession(SessionHistoryStore(directory: path), id: "wal", marker: "FICTITIOUS_DB")
    }
    try await seed()
    let marker = "FICTITIOUS_COMMITTED_WAL_78B0"
    let (writer, input) = try await startSQLite(path, script: """
        PRAGMA journal_mode = WAL;
        PRAGMA wal_autocheckpoint = 0;
        UPDATE questions SET original = '\(marker)';
        BEGIN IMMEDIATE;
        """)
    defer { killFixture(writer) }
    let wal = historyFile(path, suffix: "-wal")
    let shm = historyFile(path, suffix: "-shm")
    let lock = path.appending(path: ".lock")
    #expect(try containsMarker(marker, in: wal))
    #expect(try !containsMarker(marker, in: shm))
    #expect(try !containsMarker(marker, in: historyFile(path)))
    for file in [wal, shm, lock] {
        #expect(try permissions(file) == 0o600)
        try FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: file.path)
    }
    let store = SessionHistoryStore(directory: path)
    await #expect(throws: HistoryError.unavailable) { try await store.sessions() }
    for file in [wal, shm, lock] { #expect(try permissions(file) == 0o600) }
    #expect(try containsMarker(marker, in: wal))
    killFixture(writer)
    try input.fileHandleForWriting.close()

    #expect(try await store.detail("wal")?.questions.first?.original == marker)
    #expect(!FileManager.default.fileExists(atPath: wal.path))
    #expect(!FileManager.default.fileExists(atPath: historyFile(path, suffix: "-journal").path))
    if FileManager.default.fileExists(atPath: shm.path) {
        #expect(try permissions(shm) == 0o600)
        #expect(try !containsMarker(marker, in: shm))
    }
    try await checkDatabase(path, sessions: 1, questions: 1, generations: 1)
    try await store.delete("wal")
    #expect(try !containsMarker(marker, in: historyFile(path)))
    try await checkDatabase(path, sessions: 0, questions: 0, generations: 0)
}

@Test func historyRefusesSymlinkedSidecarsWithoutTouchingTheirTargets() async throws {
    let path = directory()
    defer { try? FileManager.default.removeItem(at: path) }
    func seed() async throws {
        try await recordMarkedSession(SessionHistoryStore(directory: path), id: "session", marker: "FICTITIOUS_DB")
    }
    try await seed()
    let target = path.appending(path: "unrelated-fixture")
    let data = Data("FICTITIOUS_SIDE_CAR_LINK_TARGET".utf8)
    try data.write(to: target)
    try FileManager.default.setAttributes([.posixPermissions: 0o644], ofItemAtPath: target.path)
    try FileManager.default.createSymbolicLink(at: historyFile(path, suffix: "-journal"), withDestinationURL: target)
    await #expect(throws: HistoryError.unavailable) {
        try await SessionHistoryStore(directory: path).deleteAll()
    }
    #expect(try Data(contentsOf: target) == data)
    #expect(try permissions(target) == 0o644)
    try FileManager.default.removeItem(at: historyFile(path, suffix: "-journal"))
    #expect(try await SessionHistoryStore(directory: path).detail("session") != nil)
}

private func permissions(_ file: URL) throws -> Int? {
    try FileManager.default.attributesOfItem(atPath: file.path)[.posixPermissions] as? Int
}
