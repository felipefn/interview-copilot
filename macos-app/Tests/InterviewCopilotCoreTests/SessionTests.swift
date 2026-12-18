import Foundation
import Testing
@testable import InterviewCopilotCore

@MainActor
private final class FakeBackend: BackendClient {
    var commands: [BackendCommand] = []
    var shutdowns = 0
    var output: AsyncThrowingStream<BackendMessage, any Error>.Continuation?
    var sequence = 0
    var session = "practice"

    func launch(_ configuration: SessionConfiguration) throws -> AsyncThrowingStream<BackendMessage, any Error> {
        let (stream, continuation) = AsyncThrowingStream<BackendMessage, any Error>.makeStream()
        sequence = 0
        output = continuation
        return stream
    }
    func send(_ command: BackendCommand) throws { commands.append(command) }
    func shutdown() async { shutdowns += 1; output?.finish() }

    func emit(_ payload: BackendEvent.Payload, generation: String? = nil, segment: String? = nil,
              request: String? = nil, intents: [String]? = nil) {
        sequence += 1
        output?.yield(.event(BackendEvent(sessionId: session, seq: sequence, requestId: request,
                                       generationId: generation, segmentId: segment, questionIntents: intents, payload: payload)))
    }

    func ready() {
        emit(.ready)
        emit(.starting)
        emit(.started(.init(profile: "mobile", model: "configured", strategy: "bm25", autoQuestion: false)))
    }
}

enum WaitError: Error { case expired(String) }

@Test @MainActor func historyConsentControlsWritesAndPersistsAcrossAppLaunches() async throws {
    let suite = "interview-copilot.history-test.\(UUID())"
    let defaults = try #require(UserDefaults(suiteName: suite))
    defer { defaults.removePersistentDomain(forName: suite) }
    let directory = FileManager.default.temporaryDirectory.appending(path: suite)
    defer { try? FileManager.default.removeItem(at: directory) }
    let store = SessionHistoryStore(directory: directory)
    let preferences = SettingsStore(defaults: defaults)
    let backend = FakeBackend()
    let first = SessionViewModel(settingsStore: preferences, historyStore: store) { _ in backend }
    #expect(!first.historyEnabled)
    first.start()
    backend.ready()
    try await waitUntil("unrecorded listening") { first.state == .listening }
    first.setHistoryEnabled(true)
    #expect(!first.historyEnabled)
    backend.emit(.detected(.init(text: "Unrecorded question", kind: "direct", reason: "fixture",
                                segmentIds: ["one"], deferred: false)))
    backend.emit(.stopped(reason: "requested"))
    backend.output?.finish()
    try await waitUntil("unrecorded session finished") { !first.hasSession }
    #expect(!FileManager.default.fileExists(atPath: directory.path))
    first.setHistoryEnabled(true)
    let reopened = SessionViewModel(settingsStore: preferences, historyStore: store) { _ in FakeBackend() }
    #expect(reopened.historyEnabled)
    reopened.restoreDefaults()
    #expect(try !preferences.load().historyEnabled)
}

@Test @MainActor func disablingHistoryStopsNewQuestionsAndAnswersFromReachingAnExistingDatabase() async throws {
    let path = FileManager.default.temporaryDirectory.appending(path: "ic-opt-out-\(UUID())")
    defer { try? FileManager.default.removeItem(at: path) }
    let store = SessionHistoryStore(directory: path)
    let backend = FakeBackend()
    let model = SessionViewModel(historyStore: store) { _ in backend }
    let database = path.appending(path: "sessions.sqlite3")
    func practice(_ marker: String) async throws {
        model.start()
        backend.ready()
        backend.emit(.detected(.init(text: marker + "-question", kind: "direct", reason: "fixture",
                                    segmentIds: ["one"], deferred: false)))
        backend.emit(.answerStarted(.init(origin: "automatic", segmentIds: ["one"])), generation: "answer")
        backend.emit(.delta(marker + "-response"), generation: "answer")
        backend.emit(.completed, generation: "answer")
        backend.emit(.stopped(reason: "requested"))
        backend.output?.finish()
        try await waitUntil("practice ended") { !model.hasSession }
        #expect(model.response == marker + "-response")
    }

    try await practice("FICTITIOUS_DISABLED_5D12")
    #expect(!FileManager.default.fileExists(atPath: database.path))
    model.setHistoryEnabled(true)
    backend.session = "recorded"
    try await practice("FICTITIOUS_SAVED_66B1")
    let original = try Data(contentsOf: database)
    #expect(original.range(of: Data("FICTITIOUS_SAVED_66B1-response".utf8)) != nil)

    model.setHistoryEnabled(false)
    backend.session = "after-opt-out"
    try await practice("FICTITIOUS_OPT_OUT_74C6")
    #expect(model.historyIssue == nil)
    #expect(try await store.sessions().map(\.id) == ["recorded"])
    #expect(try Data(contentsOf: database) == original)
    #expect(try Set(FileManager.default.contentsOfDirectory(atPath: path.path)) == [".lock", "sessions.sqlite3"])
}

@Test @MainActor func inspectorIsOptInAndDoesNotPersistAsAPreference() throws {
    var configuration = SessionConfiguration()
    #expect(!configuration.inspectAnswers)
    configuration.inspectAnswers = true
    let restored = try JSONDecoder().decode(SessionConfiguration.self, from: JSONEncoder().encode(configuration))
    #expect(!restored.inspectAnswers)

    let backend = FakeBackend()
    let model = SessionViewModel { _ in backend }
    #expect(!model.configuration.inspectAnswers)
    #expect(model.answerInspection == nil)
}

@Test @MainActor func inspectorKeepsCancelledAndNewAnswersBoundToTheRightGeneration() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: "inspector-history-\(UUID())")
    defer { try? FileManager.default.removeItem(at: directory) }
    let store = SessionHistoryStore(directory: directory)
    let backend = FakeBackend()
    let model = SessionViewModel(historyStore: store) { _ in backend }
    model.setHistoryEnabled(true)
    model.configuration.inspectAnswers = true
    model.start()
    backend.ready()
    try await waitUntil("listening") { model.state == .listening }

    func report(_ id: String, _ status: String) -> String {
        """
        {"schema_version":1,"session_id":"practice","generation_id":"\(id)","status":"\(status)",
        "question_id":"fake-q","output":{"raw_visible_model_text":"Fixture raw","processed_text":"Fixture streamed"}}
        """
    }
    func start(_ id: String) {
        backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["one"])), generation: id)
        backend.emit(.delta("Visible " + id), generation: id)
    }
    func part(_ text: String, index: Int, final: Bool, id: String) {
        backend.emit(.inspection(.init(index: index, final: final, text: text, unavailable: false)), generation: id)
    }

    start("cancelled")
    backend.emit(.cancelled(reason: "requested", requestId: nil), generation: "cancelled")
    let cancelled = report("cancelled", "cancelled")
    part(String(cancelled.prefix(50)), index: 0, final: false, id: "cancelled")
    part(String(cancelled.dropFirst(50)), index: 1, final: true, id: "cancelled")
    try await waitUntil("cancelled inspection") { model.answerInspection?.status == "cancelled" }
    #expect(model.answerInspection?.sections.first(where: { $0.id == "Displayed answer" })?.text == "Visible cancelled")

    start("next")
    backend.emit(.completed, generation: "next")
    part(cancelled, index: 0, final: true, id: "cancelled")
    part(report("next", "completed"), index: 0, final: true, id: "next")
    try await waitUntil("latest inspection") { model.answerInspection?.generationID == "next" }
    let inspection = try #require(model.answerInspection)
    #expect(inspection.sections.first(where: { $0.id == "Displayed answer" })?.text == "Visible next")

    let file = FileManager.default.temporaryDirectory.appending(path: "inspector-test-\(UUID()).json")
    defer { try? FileManager.default.removeItem(at: file) }
    try inspection.write(to: file)
    #expect(try FileManager.default.attributesOfItem(atPath: file.path)[.posixPermissions] as? Int == 0o600)
    let json = try #require(JSONSerialization.jsonObject(with: Data(contentsOf: file)) as? [String: Any])
    #expect(json["generation_id"] as? String == "next")

    backend.emit(.stopped(reason: "requested"))
    backend.output?.finish()
    try await waitUntil("stopped") { !model.hasSession }
    let saved = try #require(try await store.detail(backend.session))
    #expect(saved.generations.map(\.response) == ["Visible cancelled", "Visible next"])
    let database = try Data(contentsOf: directory.appending(path: "sessions.sqlite3"))
    #expect(database.range(of: Data("Fixture raw".utf8)) == nil)
    #expect(database.range(of: Data("raw_visible_model_text".utf8)) == nil)
    model.configuration.inspectAnswers = false
    #expect(model.answerInspection == nil)
}

@Test @MainActor func historyKeepsFinalAndCancelledAnswersWhileStreamingContinues() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: "ic-record-test-\(UUID())")
    defer { try? FileManager.default.removeItem(at: directory) }
    let store = SessionHistoryStore(directory: directory)
    let backend = FakeBackend()
    let model = SessionViewModel(historyStore: store) { _ in backend }
    model.configuration.candidate = URL(fileURLWithPath: "/tmp/private-candidate.toml")
    model.configuration.jobDescription = URL(fileURLWithPath: "/tmp/private-job.md")
    model.setHistoryEnabled(true)
    model.start()
    backend.ready()
    backend.emit(.final(.init(text: "Unrelated private transcript", timestampMs: 1, final: true)), segment: "private")
    backend.emit(.detected(.init(text: "How do tasks work?", kind: "direct", reason: "fixture",
                                segmentIds: ["one"], deferred: false)))
    backend.emit(.answerStarted(.init(origin: "automatic", segmentIds: ["one"])), generation: "g1")
    backend.emit(.normalized("How do tasks work?"), generation: "g1", intents: ["explanation", "trade-off"])
    let piece = "Explain tasks. "
    for _ in 0..<2_000 { backend.emit(.delta(piece), generation: "g1") }
    backend.emit(.final(.init(text: "Audio is still being transcribed.", timestampMs: 2, final: true)), segment: "two")
    try await waitUntil("all deltas delivered while recording") { model.transcript.last?.id == "two" }
    #expect(model.response == String(repeating: piece, count: 2_000))
    #expect(model.state == .generating)
    #expect(try await store.sessions().isEmpty)

    backend.emit(.completed, generation: "g1")
    backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["one"])), generation: "g2")
    backend.emit(.delta("Partial"), generation: "g2")
    backend.emit(.cancelled(reason: "requested", requestId: nil), generation: "g2")
    backend.emit(.delta(" unexpected"), generation: "g2")
    backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["one"])), generation: "g3")
    backend.emit(.failure(.init(code: "answer_failed", message: "Sensitive diagnostics", fatal: false)), generation: "g3")
    backend.emit(.detected(.init(text: "Unanswered follow-up", kind: "follow-up", reason: "fixture",
                                segmentIds: ["three"], deferred: false)))
    backend.emit(.stopped(reason: "requested"))
    backend.output?.finish()
    try await waitUntil("history finalized") { !model.hasSession }
    let saved = try #require(try await store.detail(backend.session))
    #expect(model.historyIssue == nil)
    #expect(saved.generations.map(\.status) == [.completed, .cancelled, .failed])
    #expect(saved.generations[0].intents == ["explanation", "trade-off"])
    #expect(saved.generations[0].response == String(repeating: piece, count: 2_000))
    #expect(saved.generations[1].response == "Partial")
    #expect(saved.questions.map(\.original) == ["How do tasks work?", "Unanswered follow-up"])
    let export = String(decoding: try HistoryExport.make(saved, format: .jsonl, anonymized: false), as: UTF8.self)
    #expect(!export.contains("Unrelated private transcript"))
    #expect(!export.contains("Sensitive diagnostics"))
    #expect(!export.contains("Audio is still being transcribed."))
    #expect(!export.contains("private-candidate.toml"))
    #expect(!export.contains("private-job.md"))
}

@Test @MainActor func normalizedDeltasMatchDisplayedSQLiteAndExportedAnswer() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: "ic-normalized-answer-\(UUID())")
    defer { try? FileManager.default.removeItem(at: directory) }
    let store = SessionHistoryStore(directory: directory)
    let backend = FakeBackend()
    let model = SessionViewModel(historyStore: store) { _ in backend }
    let expected = "Use an index.\n\n- Keep \"quotes\" and {braces}."
    let raw = "{\"answer\":\"RAW_DIAGNOSTIC_ONLY\"}"
    model.configuration.inspectAnswers = true
    model.setHistoryEnabled(true)
    model.start()
    backend.ready()
    backend.emit(.final(.init(text: "How do indexes work?", timestampMs: 1, final: true)), segment: "one")
    backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["one"])), generation: "g1")
    backend.emit(.delta("Use an index."), generation: "g1")
    backend.emit(.delta("\n\n- Keep \"quotes\" and {braces}."), generation: "g1")
    backend.emit(.completed, generation: "g1")
    let report: [String: Any] = [
        "schema_version": 1, "session_id": backend.session, "generation_id": "g1",
        "status": "completed", "professional_grounding": ["decision": "insufficient_hypothetical"],
        "output": [
            "processed_text": expected, "raw_visible_model_text": raw,
            "transformations": ["json_answer_unwrapped"],
        ],
    ]
    let reportData = try JSONSerialization.data(withJSONObject: report)
    backend.emit(.inspection(.init(index: 0, final: true, text: String(decoding: reportData, as: UTF8.self),
                                  unavailable: false)), generation: "g1")
    try await waitUntil("normalized answer displayed") { model.answerInspection != nil }
    #expect(model.response == expected)
    #expect(model.answerInspection?.sections.first(where: { $0.id == "Displayed answer" })?.text == expected)
    let grounding = model.answerInspection?.sections.first(where: { $0.id == "Professional grounding" })
    #expect(grounding?.text.contains("insufficient_hypothetical") == true)
    backend.emit(.stopped(reason: "requested"))
    backend.output?.finish()
    try await waitUntil("normalized answer archived") { !model.hasSession }
    let saved = try #require(try await store.detail(backend.session))
    #expect(saved.generations.first?.response == expected)

    let exportedData = try HistoryExport.make(saved, format: .jsonl, anonymized: false)
    let exported = String(decoding: exportedData, as: UTF8.self)
    let question = try #require(exported.split(separator: "\n").last)
    let record = try #require(JSONSerialization.jsonObject(with: Data(question.utf8)) as? [String: Any])
    let payload = try #require(record["payload"] as? [String: Any])
    let generations = try #require(payload["generations"] as? [[String: Any]])
    #expect(generations.first?["response"] as? String == expected)
    let markdown = String(decoding: try HistoryExport.make(saved, format: .markdown, anonymized: false), as: UTF8.self)
    #expect(markdown.contains(expected))
    #expect(!exported.contains("RAW_DIAGNOSTIC_ONLY"))
    #expect(!markdown.contains("RAW_DIAGNOSTIC_ONLY"))
}

@MainActor
func waitUntil(_ name: String, timeout: Duration = .seconds(3), _ condition: () -> Bool) async throws {
    let limit = ContinuousClock.now + timeout
    while !condition() {
        guard ContinuousClock.now < limit else { throw WaitError.expired(name) }
        try await Task.sleep(for: .milliseconds(15))
    }
}

@Test @MainActor func revisesSegmentsAndAssociatesStreamingWithGeneration() async throws {
    let backend = FakeBackend()
    let model = SessionViewModel { _ in backend }
    model.start()
    #expect(model.state == .preparing)
    backend.ready()
    backend.emit(.partial(.init(text: "git", timestampMs: 200, final: false)), segment: "1")
    backend.emit(.partial(.init(text: "git re bass", timestampMs: 200, final: false)), segment: "1")
    backend.emit(.final(.init(text: "How do you use git re bass?", timestampMs: 200, final: true)), segment: "1")
    backend.emit(.partial(.init(text: "Old text", timestampMs: 200, final: false)), segment: "1")
    try await waitUntil("final transcript") { model.transcript.first?.final == true }
    #expect(backend.commands.map(\.type) == [.start])
    #expect(model.transcript.count == 1)
    #expect(model.state == .listening)

    model.requestAnswer()
    let request = try #require(backend.commands.last?.requestId)
    backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["1"])), generation: "g1", request: request)
    backend.emit(.normalized("How do you use Git rebase?"), generation: "g1", segment: "1", request: request)
    backend.emit(.delta("Rebase "), generation: "g1", request: request)
    backend.emit(.delta("bad"), generation: "older")
    backend.emit(.delta("replays commits."), generation: "g1", request: request)
    backend.emit(.metrics(.init(technicalRetrievalMs: 1, professionalRetrievalMs: nil, contextMs: 2,
                                firstVisibleMs: 20, generationMs: 40, endToEndMs: 48, questionUnderstandingMs: 1)),
                 generation: "g1", request: request)
    backend.emit(.completed, generation: "g1", request: request)
    try await waitUntil("response complete") { model.metrics != nil && model.state == .listening }
    #expect(model.response == "Rebase replays commits.")
    #expect(model.answerQuestion?.original == "How do you use git re bass?")
    #expect(model.answerQuestion?.normalized == "How do you use Git rebase?")
    await model.shutdown()
    #expect(backend.commands.map(\.type) == [.start, .request, .stop])
    #expect(model.state == .idle)
}

@Test @MainActor func cancelsAndIgnoresLateDeltasWhileCapturing() async throws {
    let backend = FakeBackend()
    let model = SessionViewModel { _ in backend }
    model.start()
    backend.ready()
    backend.emit(.answerStarted(.init(origin: "automatic", segmentIds: [])), generation: "g1")
    backend.emit(.delta("Kept"), generation: "g1")
    try await waitUntil("first delta") { model.response == "Kept" }
    model.cancelAnswer()
    #expect(backend.commands.last?.type == .cancel)
    #expect(model.cancellationPending)
    backend.emit(.delta(" hidden"), generation: "g1")
    backend.emit(.cancelled(reason: "requested", requestId: backend.commands.last?.requestId), generation: "g1")
    backend.emit(.delta(" obsolete"), generation: "g1")
    backend.emit(.final(.init(text: "Next question", timestampMs: 188, final: true)), segment: "2")
    try await waitUntil("continued capture") { model.transcript.last?.id == "2" }
    #expect(model.responseCancelled)
    #expect(model.response == "Kept")
    #expect(model.canRequest)
    model.requestAnswer()
    backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["2"])), generation: "g2")
    backend.emit(.delta("Obsolete"), generation: "g1")
    backend.emit(.delta("New answer"), generation: "g2")
    try await waitUntil("new response") { model.response == "New answer" }
    await model.shutdown()
    #expect(backend.shutdowns == 1)
}

@Test @MainActor func rejectsAnOutOfOrderSessionAndShutsDown() async throws {
    let backend = FakeBackend()
    let model = SessionViewModel { _ in backend }
    model.start()
    backend.emit(.ready)
    backend.sequence += 1
    backend.emit(.started(.init(profile: "mobile", model: "configured", strategy: "bm25", autoQuestion: false)))
    try await waitUntil("shutdown") { model.state == .error && !model.hasSession }
    #expect(model.canStart)
    #expect(backend.commands.map(\.type) == [.start, .stop])
}

@Test @MainActor func demoWorksWithoutLMStudio() async throws {
    let model = SessionViewModel { _ in DemoBackendClient() }
    model.configuration.autoQuestion = true
    model.start()
    try await waitUntil("demo answered", timeout: .seconds(5)) { model.metrics != nil && model.state == .listening }
    #expect(model.transcript.count == 1)
    #expect(model.answerQuestion?.normalized?.contains("Git rebase") == true)
    #expect(model.retrieval?.sources?.first?.used == true)
    await model.shutdown()
    #expect(model.state == .idle)
}

@Test @MainActor func pendingQuestionCanBeReplacedAndThenStartsWithNewGeneration() async throws {
    let backend = FakeBackend()
    let model = SessionViewModel { _ in backend }
    model.start()
    backend.ready()
    backend.emit(.answerStarted(.init(origin: "automatic", segmentIds: ["one"])), generation: "g1")
    backend.emit(.detected(.init(text: "What about widgets?", kind: "follow-up", reason: "fixture",
                                segmentIds: ["pending"], deferred: true)), segment: "pending")
    backend.emit(.detected(.init(text: "Two, what is Dart?", kind: "direct question", reason: "fixture",
                                segmentIds: ["two"], deferred: true, replacesSegmentIds: ["pending"])), segment: "two")
    try await waitUntil("replacement") { model.pendingQuestionReplaced }
    #expect(model.state == .generating)
    #expect(model.deferredQuestion?.segmentIds == ["two"])
    backend.emit(.completed, generation: "g1")
    backend.emit(.answerStarted(.init(origin: "automatic", segmentIds: ["two"])), generation: "g2")
    backend.emit(.delta("Old delta"), generation: "g1")
    backend.emit(.delta("Dart is a programming language."), generation: "g2")
    try await waitUntil("second response") { model.response == "Dart is a programming language." }
    #expect(model.deferredQuestion == nil)
    #expect(model.answerQuestion?.original == "Two, what is Dart?")
    await model.shutdown()
}

@Test @MainActor func independentQuestionsFromOneFinalKeepSeparateAnswersAndTheOriginalTranscript() async throws {
    let backend = FakeBackend()
    let model = SessionViewModel { _ in backend }
    let first = "What is eventual consistency?"
    let second = "How do Dart isolates pass messages?"
    let original = "\(first) \(second)"
    model.start()
    backend.ready()
    backend.emit(.final(.init(text: original, timestampMs: 100, final: true)), segment: "shared")
    backend.emit(.detected(.init(text: first, kind: "direct", reason: "fixture", segmentIds: ["shared"],
                                deferred: false, questionId: "first")), segment: "shared")
    backend.emit(.answerStarted(.init(origin: "automatic", segmentIds: ["shared"], questionId: "first")), generation: "g1")
    backend.emit(.detected(.init(text: second, kind: "direct", reason: "fixture", segmentIds: ["shared"],
                                deferred: true, questionId: "second")), segment: "shared")
    backend.emit(.completed, generation: "g1")
    backend.emit(.answerStarted(.init(origin: "automatic", segmentIds: ["shared"], questionId: "second")), generation: "g2")
    try await waitUntil("second answer started") { model.selectedQuestionID == "second" }
    #expect(model.liveQuestions.map(\.original) == [first, second])
    #expect(model.liveQuestions.map(\.generationIds) == [["g1"], ["g2"]])
    #expect(model.transcript.map(\.text) == [original])
    await model.shutdown()
}

@Test @MainActor func audioSelectionStaysExplicitAcrossDiscoveryAndSession() async throws {
    let backend = FakeBackend()
    let player = AudioSourceOption(id: "app:org.example.player", name: "Player", bundleId: "org.example.player")
    var discoveryCalls = 0
    var startedSource: String?
    let model = SessionViewModel(factory: { configuration in
        startedSource = configuration.audioSourceId
        return backend
    }, discoverAudio: { _ in
        discoveryCalls += 1
        return discoveryCalls == 1 ? [player] : []
    })
    await model.refreshAudioSources()
    #expect(model.audioSources.map(\.id) == [player.id])
    model.configuration.audioSourceId = player.id
    await model.refreshAudioSources()
    #expect(model.audioSources.isEmpty)
    #expect(model.configuration.audioSourceId == player.id)

    model.start()
    backend.emit(.ready)
    backend.emit(.started(.init(profile: "mobile", model: "configured", strategy: "bm25",
                                autoQuestion: false, audioSource: player)))
    try await waitUntil("audio source reported") { model.state == .listening }
    #expect(startedSource == player.id)
    #expect(model.activeAudioSource?.id == player.id)
    await model.refreshAudioSources()
    #expect(discoveryCalls == 2)

    backend.emit(.failure(.init(code: "audio_permission_denied", message: "Check System Audio Recording access.", fatal: true)))
    try await waitUntil("capture failure") { model.state == .error && !model.hasSession }
    #expect(model.error?.contains("System Audio Recording") == true)
    #expect(model.configuration.audioSourceId == player.id)
}

@Test @MainActor func pinnedLiveQuestionSurvivesStreamingPendingCancellationAndFailureWithoutSQLite() async throws {
    let path = FileManager.default.temporaryDirectory.appending(path: "ic-navigation-off-\(UUID())")
    defer { try? FileManager.default.removeItem(at: path) }
    let backend = FakeBackend()
    let model = SessionViewModel(historyStore: SessionHistoryStore(directory: path)) { _ in backend }
    func detect(_ id: String, _ text: String, _ timestamp: Int, pending: Bool = false) {
        backend.emit(.detected(.init(text: text, kind: "direct", reason: "fixture", segmentIds: [id],
                                    deferred: pending, questionId: "question-" + id, timestampMs: timestamp)))
    }
    func start(_ id: String) {
        backend.emit(.answerStarted(.init(origin: "automatic", segmentIds: [id], questionId: "question-" + id)),
                     generation: "g" + id)
    }
    model.start()
    backend.ready()
    detect("1", "What is a re base?", 1100)
    start("1")
    backend.emit(.normalized("What is a rebase?"), generation: "g1", intents: ["definition"])
    backend.emit(.delta("Answer one"), generation: "g1")
    backend.emit(.completed, generation: "g1")
    detect("2", "How do you test it?", 3300)
    start("2")
    backend.emit(.delta("Answer two "), generation: "g2")
    try await waitUntil("latest follows the second stream") { model.response == "Answer two " }
    #expect(model.followLatest)
    model.selectPreviousQuestion()
    #expect(!model.followLatest)
    #expect(model.answerQuestion?.normalized == "What is a rebase?")
    #expect(model.selectedGeneration?.intents == ["definition"])
    #expect(model.selectedQuestion?.timestampMs == 1100)
    #expect(model.response == "Answer one")
    #expect(backend.commands.map(\.type) == [.start])

    detect("3", "What would you measure?", 7000, pending: true)
    backend.emit(.delta("complete prefix"), generation: "g2")
    // Repeat the sequence number and send a different late delta with a valid new sequence.
    backend.sequence -= 1
    backend.emit(.delta("duplicate"), generation: "g2")
    backend.emit(.delta("stale"), generation: "g1")
    try await waitUntil("third detected while pinned") { model.newerQuestionCount == 2 }
    #expect(model.response == "Answer one")
    #expect(model.liveQuestions.last?.status == .pending)
    model.cancelAnswer()
    backend.emit(.cancelled(reason: "requested", requestId: backend.commands.last?.requestId), generation: "g2")
    try await waitUntil("second canceled") { model.liveQuestions[1].status == .cancelled }
    model.selectNextQuestion()
    #expect(model.response == "Answer two complete prefix")
    #expect(model.responseCancelled)

    model.returnToLatest()
    #expect(model.followLatest && model.selectedQuestionID == "question-3")
    #expect(model.response.isEmpty)
    start("3")
    backend.emit(.failure(.init(code: "answer_failed", message: "Synthetic failure", fatal: false)), generation: "g3")
    try await waitUntil("failure linked to the third row") { model.selectedGeneration?.status == .failed }
    #expect(model.selectedGeneration?.failure == "Synthetic failure")
    await model.shutdown()
    #expect(model.liveQuestions.count == 3)
    #expect(!FileManager.default.fileExists(atPath: path.path))
    model.start()
    #expect(model.liveQuestions.isEmpty && model.response.isEmpty && model.followLatest)
    backend.ready()
    try await waitUntil("restarted") { model.state == .listening }
    await model.shutdown()
}

@Test @MainActor func revisionsAndMultipleGenerationsShareQuestionWithGenerationSpecificInspectorAndHistory() async throws {
    let path = FileManager.default.temporaryDirectory.appending(path: "ic-navigation-on-\(UUID())")
    defer { try? FileManager.default.removeItem(at: path) }
    let store = SessionHistoryStore(directory: path)
    let backend = FakeBackend()
    let model = SessionViewModel(historyStore: store) { _ in backend }
    model.configuration.inspectAnswers = true
    model.setHistoryEnabled(true)
    model.start()
    backend.ready()
    // Legacy v1 omits question_id and original. Segment anchors preserve identity.
    for title in ["How should we", "How should we test this?"] {
        backend.emit(.detected(.init(text: title, kind: "direct", reason: "fixture", segmentIds: ["a"],
                                    deferred: false)))
    }
    backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["a"])), generation: "g1")
    backend.emit(.delta("First answer"), generation: "g1")
    backend.emit(.completed, generation: "g1")
    backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["a"], original: "Revised request?")), generation: "g2")
    backend.emit(.delta("Second"), generation: "g2")
    try await waitUntil("two generations") { model.response == "Second" }
    #expect(model.liveQuestions.count == 1)
    #expect(model.generationsForSelection.map(\.id) == ["g1", "g2"])
    #expect(model.answerQuestion?.original == "Revised request?")

    model.selectGeneration("g1")
    let report = """
        {"schema_version":1,"session_id":"practice","generation_id":"g1","status":"completed",
        "output":{"raw_visible_model_text":"PRIVATE_NAV_DIAGNOSTIC","processed_text":"First answer"}}
        """
    let cut = report.index(report.startIndex, offsetBy: 35)
    backend.emit(.inspection(.init(index: 0, final: false, text: String(report[..<cut]), unavailable: false)), generation: "g1")
    backend.emit(.delta(" answer"), generation: "g2")
    backend.emit(.inspection(.init(index: 1, final: true, text: String(report[cut...]), unavailable: false)), generation: "g1")
    try await waitUntil("late inspector belongs to first generation") { model.answerInspection?.generationID == "g1" }
    #expect(model.response == "First answer")
    #expect(!model.followLatest)
    model.returnToLatest()
    #expect(model.response == "Second answer")
    #expect(model.answerInspection == nil)
    backend.emit(.completed, generation: "g2")
    backend.emit(.stopped(reason: "requested"))
    backend.output?.finish()
    try await waitUntil("history finalized") { !model.hasSession }
    let history = try #require(try await store.detail(backend.session))
    #expect(history.questions.map(\.original) == ["How should we test this?"])
    #expect(history.generations.map(\.questionId) == [model.liveQuestions[0].id, model.liveQuestions[0].id])
    #expect(history.generations.map(\.response) == ["First answer", "Second answer"])
    #expect(try Data(contentsOf: path.appending(path: "sessions.sqlite3"))
        .range(of: Data("PRIVATE_NAV_DIAGNOSTIC".utf8)) == nil)
    model.selectGeneration("g1")
    #expect(model.answerInspection?.generationID == "g1")
    model.configuration.inspectAnswers = false
    #expect(model.answerInspection == nil)
}

@Test(arguments: [false, true])
@MainActor func correctedGenerationPreservesQuestionAndArchivesOnlyWithConsent(persist: Bool) async throws {
    let path = FileManager.default.temporaryDirectory.appending(path: "ic-regeneration-\(UUID())")
    defer { try? FileManager.default.removeItem(at: path) }
    let store = SessionHistoryStore(directory: path)
    let backend = FakeBackend()
    let model = SessionViewModel(historyStore: store) { _ in backend }
    model.setHistoryEnabled(persist)
    model.start()
    backend.ready()
    let original = "What is a data base indecks?"
    let correction = "What is a covering index?"
    backend.emit(.final(.init(text: original, timestampMs: 100, final: true)), segment: "one")
    backend.emit(.answerStarted(.init(origin: "automatic", segmentIds: ["one"], questionId: "q1")), generation: "g1")
    backend.emit(.normalized("What is a database index?"), generation: "g1")
    backend.emit(.delta("Previous suggestion"), generation: "g1")
    try await waitUntil("active answer") { model.state == .generating && model.canUseInterpretedQuestion }
    model.editQuestion()
    model.questionDraft = "unsent draft"
    model.restoreOriginalQuestion()
    #expect(model.questionDraft == original)
    model.cancelQuestionEdit()
    #expect(model.questionDraft == nil)
    model.editQuestion()
    model.questionDraft = correction
    model.regenerateAnswer(using: .corrected)
    #expect(backend.commands.count == 1)
    backend.emit(.detected(.init(text: "New question", kind: "direct", reason: "fixture",
                                segmentIds: ["two"], deferred: false, questionId: "q2")))
    backend.emit(.completed, generation: "g1")
    try await waitUntil("ready to regenerate") { model.canRegenerate && model.liveQuestions.count == 2 }
    #expect(model.questionDraft == correction && model.selectedQuestionID == "q1")
    model.regenerateAnswer(using: .corrected)
    model.regenerateAnswer(using: .corrected)
    #expect(backend.commands.count == 2)
    let request = try #require(backend.commands.last)
    #expect(request.regeneration?.correction == correction)
    #expect(request.regeneration?.generationId == "g1")
    let provenance = GenerationProvenance(sourceGenerationId: "g1", source: .corrected, inputText: correction)
    let config = GenerationConfiguration(profile: "mobile", model: "fixture", style: "natural", englishLevel: "C1",
                                         technicalDepth: "adaptive")
    backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["one"], questionId: "q1", original: original,
                                      provenance: provenance, configuration: config)), generation: "g2", request: request.requestId)
    backend.emit(.normalized(correction), generation: "g2")
    backend.emit(.delta("Ignored late delta"), generation: "g1")
    backend.emit(.delta("Corrected suggestion"), generation: "g2")
    backend.emit(.completed, generation: "g2")
    try await waitUntil("regenerated version") { model.selectedGeneration?.status == .completed && model.selectedGenerationID == "g2" }
    #expect(model.questionDraft == nil && model.response == "Corrected suggestion")
    #expect(model.transcript.first?.text == original && model.selectedQuestion?.original == original)
    #expect(model.selectedGeneration?.questionUsed == correction)
    #expect(model.generationsForSelection.count == 2)
    model.selectGeneration("g1")
    #expect(model.response == "Previous suggestion")
    model.regenerateAnswer(using: .interpreted)
    let interpreted = try #require(backend.commands.last)
    #expect(interpreted.regeneration?.source == .interpreted && interpreted.regeneration?.correction == nil)
    backend.emit(.failure(.init(code: "answer_in_progress", message: "Busy", fatal: false)), request: interpreted.requestId)
    try await waitUntil("rejection clears request") { model.canRegenerate }
    backend.emit(.stopped(reason: "requested"))
    backend.output?.finish()
    try await waitUntil("history finalized") { !model.hasSession }
    #expect(!model.canRegenerate && model.response == "Previous suggestion")
    if persist {
        let detail = try #require(try await store.detail(backend.session))
        #expect(detail.questions.first?.original == original)
        #expect(detail.generations.map(\.response) == ["Previous suggestion", "Corrected suggestion"])
        #expect(detail.generations.last?.configuration?.englishLevel == "C1")
        #expect(detail.generations.last?.provenance?.inputText == correction)
        #expect(detail.generations.first?.provenance == nil)
        let exported = try HistoryExport.make(detail, format: .jsonl, anonymized: true)
        #expect(!String(decoding: exported, as: UTF8.self).contains("sourceGenerationId"))
    } else {
        #expect(!FileManager.default.fileExists(atPath: path.path))
    }
}

@Test @MainActor func managedProfessionalProfileKeepsPotentialCVQuotesOutOfSessionHistory() async throws {
    let path = FileManager.default.temporaryDirectory.appending(path: "ic-cv-history-\(UUID())")
    defer { try? FileManager.default.removeItem(at: path) }
    let backend = FakeBackend()
    let model = SessionViewModel(historyStore: SessionHistoryStore(directory: path)) { _ in backend }
    model.setHistoryEnabled(true)
    model.configuration.candidate = URL(fileURLWithPath: "/tmp/fictional.interview-profile.json")
    #expect(model.historyPausedForProfessionalContext)
    model.start()
    backend.ready()
    backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["one"])), generation: "g1")
    backend.emit(.delta("Fictional CV fact"), generation: "g1")
    backend.emit(.completed, generation: "g1")
    try await waitUntil("managed answer in memory") { model.response == "Fictional CV fact" && model.state == .listening }
    await model.shutdown()
    #expect(model.historyEnabled)
    #expect(!FileManager.default.fileExists(atPath: path.path))
}

@Test @MainActor func keepsEnglishAndTranslationsIndependentAcrossRegenerationAndStop() async throws {
    let backend = FakeBackend()
    let translator = FixtureTranslator()
    let path = FileManager.default.temporaryDirectory.appending(path: "ic-translation-\(UUID())")
    defer { try? FileManager.default.removeItem(at: path) }
    let history = SessionHistoryStore(directory: path)
    let model = SessionViewModel(historyStore: history, translationService: translator) { _ in backend }
    model.setHistoryEnabled(true)
    model.start()
    backend.ready()
    backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["one"], questionId: "q1", original: "Initial question")), generation: "g1")
    backend.emit(.normalized("Used English question"), generation: "g1")
    backend.emit(.delta("Original answer"), generation: "g1")
    try await waitUntil("English first with translation off") { model.response == "Original answer" }
    #expect(translator.calls.isEmpty)
    model.configuration.translation.enabled = true
    try await waitUntil("stable question translated") { model.translationState(for: .question).text != nil }
    #expect(model.translationState(for: .answer) == .idle)
    backend.emit(.completed, generation: "g1")
    try await waitUntil("completed answer translated") { model.translationState(for: .answer).text != nil }
    #expect(model.answerQuestion?.original == "Initial question")
    #expect(model.answerQuestion?.normalized == "Used English question")
    #expect(model.response == "Original answer")

    model.editQuestion()
    model.questionDraft = "Edited English question"
    model.regenerateAnswer(using: .corrected)
    let request = try #require(backend.commands.last)
    let provenance = GenerationProvenance(sourceGenerationId: "g1", source: .corrected, inputText: "Edited English question")
    backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["one"], questionId: "q1",
                                      original: "Initial question", provenance: provenance)),
                 generation: "g2", request: request.requestId)
    backend.emit(.normalized("Edited English question"), generation: "g2")
    backend.emit(.delta("Second English answer"), generation: "g2")
    backend.emit(.completed, generation: "g2")
    try await waitUntil("regenerated translations") { model.translationState(for: .answer).text?.contains("Second English") == true }
    #expect(model.translationState(for: .question).text?.contains("Edited English") == true)

    backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["two"], questionId: "q2", original: "Other question")), generation: "g3")
    backend.emit(.normalized("Other question"), generation: "g3")
    backend.emit(.delta("Cancelled response"), generation: "g3")
    backend.emit(.cancelled(reason: "requested", requestId: nil), generation: "g3")
    try await waitUntil("third cancelled") { model.liveQuestions.count == 2 && model.state == .listening }
    model.returnToLatest()
    #expect(model.selectedGenerationID == "g3")
    #expect(model.translationState(for: .answer) == .idle)

    await model.shutdown()
    model.selectQuestion("q1")
    model.selectGeneration("g1")
    #expect(model.response == "Original answer")
    #expect(model.translationState(for: .question).text?.contains("Used English") == true)
    #expect(model.translationState(for: .answer).text?.contains("Original answer") == true)
    let calls = translator.calls.count
    model.requestTranslation(of: .answer)
    #expect(translator.calls.count == calls)
    let detail = try #require(try await history.detail(backend.session))
    #expect(detail.generations.first?.response == "Original answer")
    let database = try Data(contentsOf: path.appending(path: "sessions.sqlite3"))
    #expect(database.range(of: Data("Tradução de teste".utf8)) == nil)
    model.releaseTranslations()
    #expect(model.translationState(for: .answer) == .idle)
    #expect(model.response == "Original answer")
}

@Test @MainActor func continuesStreamingAndCaptureWhileATranslationIsSuspended() async throws {
    let backend = FakeBackend()
    let translator = FixtureTranslator()
    translator.manual = true
    let model = SessionViewModel(translationService: translator) { _ in backend }
    model.configuration.translation.enabled = true
    model.start()
    backend.ready()
    backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["one"], questionId: "q1", original: "First question")),
                 generation: "g1")
    backend.emit(.normalized("First question"), generation: "g1")
    try await waitUntil("question translation suspended") { translator.calls.count == 1 }
    backend.emit(.delta("English arrives first"), generation: "g1")
    try await waitUntil("English renders while translation is pending") { model.response == "English arrives first" }
    #expect(model.translationState(for: .question) == .translating)
    #expect(model.translationState(for: .answer) == .idle)
    backend.emit(.completed, generation: "g1")
    backend.emit(.final(.init(text: "Second question", timestampMs: 200, final: true)), segment: "two")
    try await waitUntil("capture ready for next answer") { model.canRequest }
    model.requestAnswer()
    let request = try #require(backend.commands.last)
    backend.emit(.answerStarted(.init(origin: "manual", segmentIds: ["two"], questionId: "q2", original: "Second question")),
                 generation: "g2", request: request.requestId)
    backend.emit(.normalized("Second question"), generation: "g2")
    backend.emit(.delta("New English response"), generation: "g2")
    try await waitUntil("second answer streaming") { model.response == "New English response" }
    #expect(translator.calls.count == 1)
    model.releaseTranslations()
    translator.deliver("Discard this result")
    await model.shutdown()
    #expect(model.translationState(for: .question) == .idle)
    #expect(model.response == "New English response")
}

@Test @MainActor func followLatestWaitsForStreamingAnswerBeforeMovingToDeferredQuestion() async throws {
    let path = FileManager.default.temporaryDirectory.appending(path: "ic-follow-\(UUID())")
    defer { try? FileManager.default.removeItem(at: path) }
    let backend = FakeBackend()
    let model = SessionViewModel(historyStore: SessionHistoryStore(directory: path)) { _ in backend }
    model.start()
    backend.ready()
    backend.emit(.detected(.init(text: "Where do you see yourself in five years?", kind: "direct", reason: "fixture",
                                 segmentIds: ["1"], deferred: false, questionId: "question-1", timestampMs: 100)))
    backend.emit(.answerStarted(.init(origin: "automatic", segmentIds: ["1"], questionId: "question-1")), generation: "g1")
    backend.emit(.delta("In five years"), generation: "g1")
    backend.emit(.detected(.init(text: "And finally, what are your salary expectations?", kind: "direct", reason: "fixture",
                                 segmentIds: ["2"], deferred: true, questionId: "question-2", timestampMs: 2000)))
    try await waitUntil("deferred question listed") { model.liveQuestions.count == 2 }
    #expect(model.selectedQuestionID == "question-1" && model.response == "In five years" && model.followLatest)
    backend.emit(.completed, generation: "g1")
    backend.emit(.answerStarted(.init(origin: "automatic", segmentIds: ["2"], questionId: "question-2")), generation: "g2")
    try await waitUntil("follows once the next answer starts") { model.selectedQuestionID == "question-2" }
    await model.shutdown()
}

// MARK: - Continuous conversation translation

@MainActor
private func conversationSession(_ translator: FixtureTranslator, enabled: Bool = true) async throws
    -> (SessionViewModel, FakeBackend) {
    let backend = FakeBackend()
    let model = SessionViewModel(translationService: translator) { _ in backend }
    model.configuration.translation.enabled = enabled
    model.start()
    backend.ready()
    try await waitUntil("listening") { model.state == .listening }
    return (model, backend)
}

@MainActor
private func say(_ backend: FakeBackend, _ id: String, _ text: String, final: Bool = true, at ms: Int = 0) {
    let line = BackendEvent.Transcript(text: text, timestampMs: ms, final: final)
    backend.emit(final ? .final(line) : .partial(line), segment: id)
}

@Test @MainActor func translatesAStatementWithoutRequestingAnAnswer() async throws {
    let translator = FixtureTranslator()
    let (model, backend) = try await conversationSession(translator)
    say(backend, "s1", "We're currently migrating our native applications to Flutter.")
    try await waitUntil("statement translated") { model.conversationTranslation(for: "s1").text != nil }
    #expect(model.liveQuestions.isEmpty)
    #expect(!backend.commands.contains { $0.type == .request || $0.type == .regenerate })
    #expect(model.transcript.first?.text == "We're currently migrating our native applications to Flutter.")
    await model.shutdown()
}

@Test @MainActor func translatesStatementsAndAQuestionThatAloneGeneratesAnAnswer() async throws {
    let translator = FixtureTranslator()
    let (model, backend) = try await conversationSession(translator)
    say(backend, "s1", "We're migrating part of our Android application to Flutter.", at: 0)
    say(backend, "s2", "The existing application still depends on a few native SDKs.", at: 3000)
    say(backend, "s3", "How would you approach that migration?", at: 6000)
    backend.emit(.detected(.init(text: "How would you approach that migration?", kind: "direct", reason: "fixture",
                                 segmentIds: ["s3"], deferred: false, questionId: "q1", timestampMs: 6000)))
    backend.emit(.answerStarted(.init(origin: "automatic", segmentIds: ["s3"], questionId: "q1")), generation: "g1")
    backend.emit(.delta("I would migrate screen by screen."), generation: "g1")
    backend.emit(.completed, generation: "g1")
    try await waitUntil("all lines translated") {
        ["s1", "s2", "s3"].allSatisfy { model.conversationTranslation(for: $0).text != nil }
    }
    #expect(model.liveQuestions.map(\.segmentIds) == [["s3"]])
    #expect(model.generation("g1")?.response == "I would migrate screen by screen.")
    try await waitUntil("answer translated") { model.answerTranslation(for: "g1").text != nil }
    // Each line once, in order, besides the question/answer pipeline's own translations.
    let lines = translator.calls.flatMap { $0 }
    #expect(lines.filter { $0.contains("Android application") }.count == 1)
    #expect(lines.firstIndex { $0.contains("Android") }! < lines.firstIndex { $0.contains("native") }!)
    #expect(!backend.commands.contains { $0.type == .request || $0.type == .regenerate })
    await model.shutdown()
}

@Test @MainActor func translatesOnlyTheFinalRevisionOnceWithoutDuplicates() async throws {
    let translator = FixtureTranslator()
    let (model, backend) = try await conversationSession(translator)
    say(backend, "s1", "We are migrating", final: false)
    say(backend, "s1", "We are migrating our apps", final: false)
    try await waitUntil("partials shown") { model.transcript.first?.text == "We are migrating our apps" }
    #expect(model.conversationTranslation(for: "s1") == .idle)
    say(backend, "s1", "We are migrating our apps to Flutter.")
    try await waitUntil("final translated") { model.conversationTranslation(for: "s1").text != nil }
    say(backend, "s1", "We are migrating our apps to Flutter.")
    say(backend, "s1", "A late revision after final", final: false)
    try await Task.sleep(for: .milliseconds(50))
    #expect(translator.calls == [["We are migrating our apps to"]])
    #expect(model.transcript.count == 1 && model.transcript[0].text == "We are migrating our apps to Flutter.")
    await model.shutdown()
}

@Test @MainActor func dropsALateConversationResultFromThePreviousSession() async throws {
    let translator = FixtureTranslator()
    translator.manual = true
    let (model, backend) = try await conversationSession(translator)
    say(backend, "s1", "Old session line.")
    try await waitUntil("old line translating") { translator.calls.count == 1 }
    await model.shutdown()
    backend.session = "second"
    model.start()
    backend.ready()
    try await waitUntil("second session") { model.state == .listening }
    translator.deliver("Linha da sessão antiga")
    say(backend, "s1", "New session line.")
    try await waitUntil("new line requested") { translator.calls.count == 2 }
    #expect(model.conversationTranslation(for: "s1") == .translating)
    translator.deliver("Linha nova")
    try await waitUntil("new result") { model.conversationTranslation(for: "s1").text == "Linha nova" }
    await model.shutdown()
}

@Test @MainActor func keepsAnOlderAnswerOpenWhileNewLinesAreTranslated() async throws {
    let translator = FixtureTranslator()
    let (model, backend) = try await conversationSession(translator)
    for (n, id) in ["q1", "q2"].enumerated() {
        say(backend, "s\(n)", "Question number \(n)?")
        backend.emit(.detected(.init(text: "Question number \(n)?", kind: "direct", reason: "fixture",
                                     segmentIds: ["s\(n)"], deferred: false, questionId: id)))
        backend.emit(.answerStarted(.init(origin: "automatic", segmentIds: ["s\(n)"], questionId: id)), generation: "g\(n)")
        backend.emit(.delta("Answer \(n)"), generation: "g\(n)")
        backend.emit(.completed, generation: "g\(n)")
    }
    try await waitUntil("two answers") { model.liveQuestions.count == 2 && model.state == .listening }
    model.selectQuestion("q1")
    say(backend, "s9", "Meanwhile the interviewer keeps talking about the team.")
    try await waitUntil("new line translated") { model.conversationTranslation(for: "s9").text != nil }
    #expect(model.selectedQuestionID == "q1" && model.response == "Answer 0" && !model.followLatest)
    model.returnToLatest()
    #expect(model.selectedQuestionID == "q2" && model.followLatest)
    await model.shutdown()
}

@Test @MainActor func conversationTranslationOffMakesNoCallsAndCatchesUpWhenTurnedOn() async throws {
    let translator = FixtureTranslator()
    let (model, backend) = try await conversationSession(translator, enabled: false)
    say(backend, "s1", "First statement.")
    try await waitUntil("line shown") { model.transcript.count == 1 }
    #expect(model.conversationTranslation(for: "s1") == .idle && translator.calls.isEmpty)
    model.configuration.translation.enabled = true
    model.configuration.translation.translateConversation = false
    say(backend, "s2", "Second statement.")
    try await waitUntil("second line shown") { model.transcript.count == 2 }
    #expect(translator.calls.isEmpty)
    model.configuration.translation.translateConversation = true
    try await waitUntil("recent lines caught up") {
        model.conversationTranslation(for: "s1").text != nil && model.conversationTranslation(for: "s2").text != nil
    }
    await model.shutdown()
}

@Test @MainActor func reportsATranslationErrorPerLineAndRetries() async throws {
    let translator = FixtureTranslator()
    translator.failure = .failed
    let (model, backend) = try await conversationSession(translator)
    say(backend, "s1", "This line fails first.")
    try await waitUntil("failure shown") { model.conversationTranslation(for: "s1") == .failed(.failed) }
    #expect(model.transcript.first?.text == "This line fails first.")
    translator.failure = nil
    model.retryConversationTranslation("s1")
    try await waitUntil("retry succeeds") { model.conversationTranslation(for: "s1").text != nil }
    await model.shutdown()
}

@Test @MainActor func keepsTechnicalTermsLiteralWithoutChangingTheEnglishLine() async throws {
    let translator = FixtureTranslator()
    let (model, backend) = try await conversationSession(translator)
    let line = "We use Riverpod and BLoC with a MethodChannel to Kotlin, plus GraphQL over REST in CI/CD."
    say(backend, "s1", line)
    try await waitUntil("translated") { model.conversationTranslation(for: "s1").text != nil }
    let sent = translator.calls.flatMap { $0 }
    for term in ["Riverpod", "BLoC", "MethodChannel", "Kotlin", "GraphQL", "REST", "CI", "CD"] {
        #expect(!sent.contains { $0.contains(term) }, "\(term) was sent for translation")
        #expect(model.conversationTranslation(for: "s1").text?.contains(term) == true)
    }
    #expect(model.transcript.first?.text == line)
    await model.shutdown()
}

@Test func conversationPreferenceDefaultsOnForSettingsSavedBeforeIt() throws {
    let saved = Data(#"{"enabled":true,"target":"pt-BR","translateQuestions":false,"translateAnswers":true}"#.utf8)
    let preferences = try JSONDecoder().decode(TranslationPreferences.self, from: saved)
    #expect(preferences.enabled && !preferences.translateQuestions && preferences.translateConversation)
}
