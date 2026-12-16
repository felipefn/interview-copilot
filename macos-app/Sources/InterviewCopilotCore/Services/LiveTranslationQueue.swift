import Foundation
import Observation

@MainActor
@Observable
final class LiveTranslationQueue {
    struct Key: Hashable {
        let session: String
        let question: String
        let generation: String
        let part: TranslationPart
        let target: TranslationTarget
    }

    private struct Entry {
        let source: String
        let revision: UUID
        var state: LiveTranslationState
    }

    private struct Job {
        let key: Key
        let revision: UUID
        let source: String
        var priority: Int
    }

    private(set) var availability: TranslationAvailability = .unchecked
    private var entries: [Key: Entry] = [:]
    @ObservationIgnored private let service: any LocalTranslationService
    @ObservationIgnored private var pending: [Job] = []
    @ObservationIgnored private var active: Job?
    @ObservationIgnored private var worker: Task<Void, Never>?

    init(service: any LocalTranslationService) { self.service = service }

    func state(for key: Key) -> LiveTranslationState { entries[key]?.state ?? .idle }

    func refresh(for target: TranslationTarget) async {
        let status = await service.availability(for: target)
        if !Task.isCancelled { availability = status }
    }

    func enqueue(_ key: Key, source: String, selected: Bool, retry: Bool = false) {
        guard !source.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { return }
        let priority = retry ? 2 : selected && key.part == .question ? 1 : 0
        if selected && key.part == .question {
            for index in pending.indices where pending[index].key != key && pending[index].priority == 1 {
                pending[index].priority = 0
            }
        }
        if let entry = entries[key], entry.source == source {
            switch entry.state {
            case .queued:
                if let index = pending.firstIndex(where: { $0.key == key }) {
                    pending[index].priority = max(pending[index].priority, priority)
                }
                return
            case .failed where retry: break
            default: return
            }
        }
        pending.removeAll { $0.key == key }
        if active?.key == key { cancelActive() }
        let revision = UUID()
        let failure: LocalTranslationError?
        if source.utf8.count > 65_536 {
            failure = .textTooLong
        } else if retry {
            failure = nil
        } else {
            switch availability {
            case .unsupported: failure = .unsupported
            case .needsDownload: failure = .resourcesUnavailable
            default: failure = nil
            }
        }
        if let failure {
            entries[key] = Entry(source: source, revision: revision, state: .failed(failure))
            return
        }

        let job = Job(key: key, revision: revision, source: source, priority: priority)
        entries[key] = Entry(source: source, revision: revision, state: .queued)
        pending.append(job)
        if pending.count > 12, let index = pending.indices.reversed().min(by: { pending[$0].priority < pending[$1].priority }) {
            entries.removeValue(forKey: pending.remove(at: index).key)
        }
        pump()
    }

    func keep(_ preferences: TranslationPreferences) {
        pending.removeAll { !preferences.includes($0.key.part) || preferences.target != $0.key.target }
        entries = entries.filter { preferences.includes($0.key.part) && preferences.target == $0.key.target }
        if let active, entries[active.key] == nil { cancelActive() }
    }

    func reset() {
        pending.removeAll()
        entries.removeAll()
        cancelActive()
    }

    private func cancelActive() {
        if worker?.isCancelled == false {
            worker?.cancel()
            service.cancel()
        }
    }

    private func pump() {
        guard worker == nil,
              let index = pending.indices.max(by: { pending[$0].priority < pending[$1].priority }) else { return }
        let job = pending.remove(at: index)
        active = job
        entries[job.key]?.state = .translating
        worker = Task { [weak self] in
            guard let self else { return }
            let result = await translate(job)
            if !Task.isCancelled, entries[job.key]?.revision == job.revision {
                entries[job.key]?.state = result
                if case .failed(.resourcesUnavailable) = result { availability = .needsDownload }
            }
            worker = nil
            active = nil
            pump()
        }
    }

    private func translate(_ job: Job) async -> LiveTranslationState {
        do {
            if availability == .unchecked || (job.priority == 2 && availability != .installed) {
                await refresh(for: job.key.target)
            }
            try Task.checkCancellation()
            switch availability {
            case .installed: break
            case .unsupported: return .failed(.unsupported)
            default: return .failed(.resourcesUnavailable)
            }
            let start = ContinuousClock.now
            let document = TranslationDocument(job.source)
            guard document.segments.count <= 256 else { return .failed(.textTooLong) }
            let translated = document.segments.isEmpty ? [] : try await service.translate(document.segments, to: job.key.target)
            let text = try document.render(translated)
            let elapsed = start.duration(to: .now).components
            let milliseconds = Double(elapsed.seconds) * 1_000 + Double(elapsed.attoseconds) / 1e15
            return .ready(text: text, durationMs: milliseconds)
        } catch let error as LocalTranslationError {
            return .failed(error)
        } catch {
            return .failed(.failed)
        }
    }
}
