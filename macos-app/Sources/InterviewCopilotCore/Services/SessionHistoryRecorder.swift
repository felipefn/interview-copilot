import Foundation

@MainActor
final class SessionHistoryRecorder {
    private struct QuestionKey: Hashable {
        let segmentIds: [String]
        let original: String
    }

    private let store: SessionHistoryStore
    private let sessionId: String
    private let report: (String) -> Void
    private var recordedQuestions: [QuestionKey: HistoryQuestion] = [:]
    private var active: HistoryGeneration?
    private var activeQuestion: HistoryQuestion?
    private var dirty = false
    private var lastCheckpoint = ContinuousClock.now
    private var timer: Task<Void, Never>?
    private var pending: Task<Void, Never>?

    init(store: SessionHistoryStore, session: HistorySession, report: @escaping (String) -> Void) {
        self.store = store
        self.sessionId = session.id
        self.report = report
        enqueue(.start(session), at: session.startedAt)
        timer = Task { [weak self] in
            while !Task.isCancelled {
                do { try await Task.sleep(for: .seconds(1)) }
                catch { break }
                guard let self else { break }
                checkpoint()
            }
        }
    }

    func detected(_ question: BackendEvent.Question) {
        let record = findQuestion(question.text, segments: question.segmentIds, kind: question.kind)
        enqueue(.question(record))
    }

    func startGeneration(_ id: String, origin: String, original: String, segments: [String]) {
        let question = findQuestion(original, segments: segments)
        let generation = HistoryGeneration(id: id, questionId: question.id, startedAt: .now, origin: origin)
        active = generation
        activeQuestion = question
        dirty = false
        enqueue(.generation(generation, question: question))
    }

    func interpreted(_ text: String, intents: [String]?) {
        active?.interpreted = text
        active?.intents = intents ?? []
        dirty = true
    }

    func retrieved(_ result: BackendEvent.Retrieval) {
        active?.retrieval = HistoryRetrieval(result)
        dirty = true
    }

    func append(_ piece: String) {
        active?.response.append(piece)
        dirty = true
    }

    func timing(_ timing: BackendEvent.Metrics) {
        active?.metrics = timing
        dirty = true
    }

    func finishGeneration(_ status: HistoryGeneration.Status) {
        if let result = terminalGeneration(status, at: .now) {
            enqueue(.generation(result.0, question: result.1))
        }
    }

    func finishSession(_ status: HistorySession.Status, at now: Date) async {
        pauseCheckpoints()
        let result = terminalGeneration(status == .failed ? .failed : .interrupted, at: now)
        enqueue(.finish(status, generation: result?.0, question: result?.1), at: now)
        await pending?.value
    }

    func pauseCheckpoints() { timer?.cancel() }

    private func terminalGeneration(_ status: HistoryGeneration.Status, at date: Date) -> (HistoryGeneration, HistoryQuestion?)? {
        guard var generation = active else { return nil }
        generation.status = status
        generation.endedAt = max(date, generation.startedAt)
        let question = activeQuestion
        active = nil
        activeQuestion = nil
        dirty = false
        return (generation, question)
    }

    private func findQuestion(_ original: String, segments: [String], kind: String? = nil) -> HistoryQuestion {
        let key = QuestionKey(segmentIds: segments, original: original)
        let previous = recordedQuestions[key]
        let record = HistoryQuestion(id: previous?.id ?? UUID().uuidString, original: original,
                                     kind: kind ?? previous?.kind)
        recordedQuestions[key] = record
        return record
    }

    private func checkpoint() {
        if dirty, let active {
            dirty = false
            enqueue(.generation(active, question: activeQuestion))
        } else if lastCheckpoint.duration(to: .now) >= .seconds(10) {
            enqueue(.heartbeat)
        }
    }

    private func enqueue(_ change: HistoryWrite, at date: Date = .now) {
        lastCheckpoint = .now
        let previous = pending
        pending = Task { [weak self, store, sessionId] in
            await previous?.value
            do { try await store.write(change, sessionId: sessionId, at: date) }
            catch { self?.report((error as? HistoryError ?? .unavailable).localizedDescription) }
        }
    }
}
