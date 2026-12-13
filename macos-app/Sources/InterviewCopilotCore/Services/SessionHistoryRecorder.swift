import Foundation

@MainActor
final class SessionHistoryRecorder {
    private let store: SessionHistoryStore
    private let sessionId: String
    private let report: (String) -> Void
    private weak var activeLiveGeneration: LiveGeneration?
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

    func detected(_ question: LiveQuestion) {
        enqueue(.question(historyQuestion(question)))
    }

    func startGeneration(_ liveGeneration: LiveGeneration, question: LiveQuestion) {
        let record = historyQuestion(question)
        let generation = HistoryGeneration(id: liveGeneration.id, questionId: record.id,
                                           startedAt: .now, origin: liveGeneration.origin,
                                           provenance: liveGeneration.provenance, configuration: liveGeneration.configuration)
        active = generation
        activeQuestion = record
        activeLiveGeneration = liveGeneration
        dirty = false
        enqueue(.generation(generation, question: record))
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

    func responseChanged() { dirty = true }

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
        generation.response = activeLiveGeneration?.response ?? ""
        generation.status = status
        generation.endedAt = max(date, generation.startedAt)
        let question = activeQuestion
        active = nil
        activeQuestion = nil
        activeLiveGeneration = nil
        dirty = false
        return (generation, question)
    }

    private func historyQuestion(_ question: LiveQuestion) -> HistoryQuestion {
        HistoryQuestion(id: question.id, original: question.original, kind: question.kind)
    }

    private func checkpoint() {
        if dirty, var active {
            dirty = false
            active.response = activeLiveGeneration?.response ?? ""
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
