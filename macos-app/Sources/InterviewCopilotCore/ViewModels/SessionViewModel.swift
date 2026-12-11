import Foundation
import Observation

@MainActor
@Observable
public final class SessionViewModel {
    public enum State: String {
        case idle = "Ready"
        case preparing = "Preparing"
        case listening = "Listening"
        case generating = "Generating"
        case stopping = "Stopping"
        case error = "Error"
    }

    public struct Segment: Identifiable {
        public let id: String
        public let text: String
        public let timestampMs: Int
        public let final: Bool
    }

    public struct Question {
        public let original: String
        public fileprivate(set) var normalized: String?
        public let segmentIds: [String]
    }

    public var configuration = SessionConfiguration() {
        didSet {
            guard configuration != oldValue else { return }
            backendCheck = nil
            if oldValue.inspectAnswers && !configuration.inspectAnswers { clearInspection() }
            persistSettings()
        }
    }
    public var textSize = PracticeSettings.defaultTextSize {
        didSet { if textSize != oldValue { persistSettings() } }
    }
    public private(set) var settingsIssue: String?
    public private(set) var historyEnabled = false
    public private(set) var historyIssue: String?
    public private(set) var historyRevision = 0
    public let historyStore: SessionHistoryStore?
    public private(set) var backendCheck: BackendDiagnostic?
    public private(set) var isCheckingBackend = false
    public private(set) var state: State = .idle
    public private(set) var transcript: [Segment] = []
    public private(set) var latestQuestion: Question?
    public private(set) var answerQuestion: Question?
    public private(set) var deferredQuestion: Question?
    public private(set) var pendingQuestionReplaced = false
    public private(set) var response = ""
    public private(set) var retrieval: BackendEvent.Retrieval?
    public private(set) var metrics: BackendEvent.Metrics?
    public private(set) var answerInspection: AnswerInspection?
    public private(set) var inspectionUnavailable = false
    public private(set) var error: String?
    public private(set) var diagnostic: String?
    public private(set) var failureDiagnostic: String?
    public private(set) var activeModel: String?
    public private(set) var activeAudioSource: AudioSourceOption?
    public private(set) var audioSources: [AudioSourceOption] = []
    public private(set) var audioDiscoveryError: String?
    public private(set) var isRefreshingAudio = false
    public private(set) var responseCancelled = false
    public private(set) var cancellationPending = false

    @ObservationIgnored private let factory: @MainActor (SessionConfiguration) -> any BackendClient
    @ObservationIgnored private let discoverAudio: @MainActor (URL?) async throws -> [AudioSourceOption]
    @ObservationIgnored private let settingsStore: SettingsStore?
    @ObservationIgnored private let diagnoseBackend: @MainActor (SessionConfiguration) async -> BackendDiagnostic
    @ObservationIgnored private var restoringSettings = false
    private var client: (any BackendClient)?
    @ObservationIgnored private var eventTask: Task<Void, Never>?
    @ObservationIgnored private var shutdownTask: Task<Void, Never>?
    @ObservationIgnored private var segmentIndexes: [String: Int] = [:]
    @ObservationIgnored private var sessionId: String?
    @ObservationIgnored private var lastSequence = 0
    @ObservationIgnored private var activeGeneration: String?
    @ObservationIgnored private var inspectionGeneration: String?
    @ObservationIgnored private var inspectionData = Data()
    @ObservationIgnored private var nextInspectionPart = 0
    @ObservationIgnored private var inspectionTask: Task<Void, Never>?
    @ObservationIgnored private var seenGenerations = Set<String>()
    private var answerRequest: String?
    @ObservationIgnored private var cancelRequest: String?
    @ObservationIgnored private var sawStop = false
    @ObservationIgnored private var historyRecorder: SessionHistoryRecorder?
    @ObservationIgnored private var historyEnd: (HistorySession.Status, Date)?

    public convenience init(settingsStore: SettingsStore? = nil,
                            historyStore: SessionHistoryStore? = nil,
                            factory: @escaping @MainActor (SessionConfiguration) -> any BackendClient) {
        self.init(settingsStore: settingsStore, historyStore: historyStore, factory: factory,
                  discoverAudio: AudioSourceCatalog.discover)
    }

    init(settingsStore: SettingsStore? = nil,
         historyStore: SessionHistoryStore? = nil,
         factory: @escaping @MainActor (SessionConfiguration) -> any BackendClient,
         discoverAudio: @escaping @MainActor (URL?) async throws -> [AudioSourceOption],
         diagnoseBackend: @escaping @MainActor (SessionConfiguration) async -> BackendDiagnostic = BackendDiagnostics.check) {
        self.factory = factory
        self.discoverAudio = discoverAudio
        self.settingsStore = settingsStore
        self.historyStore = historyStore
        self.diagnoseBackend = diagnoseBackend
        do {
            let settings = try settingsStore?.load() ?? PracticeSettings()
            configuration = settings.session
            textSize = settings.textSize
            historyEnabled = settings.historyEnabled
        } catch {
            settingsIssue = error.localizedDescription
        }
    }

    public var hasValidEndpoint: Bool { SessionConfiguration.localEndpoint(configuration.endpoint) != nil }
    public var hasValidSilenceInterval: Bool { configuration.questionSilenceMS.isFinite && configuration.questionSilenceMS > 0 }

    public func restoreDefaults() {
        guard !hasSession, !isCheckingBackend else { return }
        restoringSettings = true
        defer { restoringSettings = false }
        var defaults = settingsStore?.restoreDefaults() ?? PracticeSettings()
        defaults.session.demo = configuration.demo
        configuration = defaults.session
        textSize = defaults.textSize
        historyEnabled = defaults.historyEnabled
        backendCheck = nil
        settingsIssue = nil
    }

    public func setHistoryEnabled(_ enabled: Bool) {
        guard !hasSession, historyStore != nil, historyEnabled != enabled else { return }
        historyEnabled = enabled
        persistSettings()
    }

    public func checkBackend() async {
        guard !hasSession, !configuration.demo, !isCheckingBackend else { return }
        isCheckingBackend = true
        backendCheck = nil
        let checked = configuration
        defer { isCheckingBackend = false }
        let result = await diagnoseBackend(checked)
        guard !Task.isCancelled, !hasSession, checked == configuration else { return }
        backendCheck = result
    }

    private func persistSettings() {
        guard !restoringSettings, let settingsStore else { return }
        do {
            try settingsStore.save(.init(session: configuration, textSize: textSize, historyEnabled: historyEnabled))
            settingsIssue = nil
        } catch let error as SettingsStore.StoreError {
            settingsIssue = error.localizedDescription
        } catch {
            settingsIssue = "Preferences could not be saved."
        }
    }

    public func refreshAudioSources() async {
        guard !hasSession, !configuration.demo, !isRefreshingAudio else { return }
        isRefreshingAudio = true
        let project = configuration.project
        defer { isRefreshingAudio = false }
        do {
            let sources = try await discoverAudio(project)
            guard !hasSession, project == configuration.project else { return }
            audioSources = sources
            audioDiscoveryError = nil
        } catch is CancellationError {
            return
        } catch {
            guard !hasSession, project == configuration.project else { return }
            audioDiscoveryError = error.localizedDescription
        }
    }

    public var canStart: Bool { client == nil && (state == .idle || state == .error) }
    public var canRequest: Bool {
        state == .listening && answerRequest == nil && (transcript.contains { !$0.text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty })
    }
    public var canCancel: Bool { state == .generating && !cancellationPending }
    public var hasSession: Bool { client != nil }

    public func start() {
        guard canStart else { return }
        reset()
        state = .preparing
        let client = factory(configuration)
        do {
            let messages = try client.launch(configuration)
            self.client = client
            eventTask = Task { [weak self] in
                await self?.consume(messages, client: client)
            }
        } catch {
            fail(error.localizedDescription)
        }
    }

    public func requestAnswer() {
        guard canRequest else { return }
        let command = BackendCommand(.request)
        answerRequest = command.requestId
        error = nil
        if !send(command) { answerRequest = nil }
    }

    public func cancelAnswer() {
        guard canCancel else { return }
        let command = BackendCommand(.cancel)
        cancelRequest = command.requestId
        cancellationPending = true
        if !send(command) {
            cancellationPending = false
            cancelRequest = nil
        }
    }

    public func stop() {
        guard client != nil, state != .stopping else { return }
        state = .stopping
        beginShutdown()
    }

    public func shutdown() async {
        stop()
        await eventTask?.value
    }

    public func dismissError() {
        error = nil
        failureDiagnostic = nil
    }

    private func consume(_ messages: AsyncThrowingStream<BackendMessage, any Error>, client: any BackendClient) async {
        do {
            for try await message in messages {
                switch message {
                case .event(let event): try apply(event)
                case .diagnostic(let text):
                    let sanitized = text.split(whereSeparator: \.isNewline).last ?? ""
                    diagnostic = String(sanitized.prefix(320))
                }
            }
            if !sawStop && state != .stopping && state != .error {
                fail(BackendLaunchError.outputClosed.localizedDescription)
            }
        } catch {
            if state != .error {
                if case BackendLaunchError.exited(let status) = error {
                    failureDiagnostic = "Backend exit status \(status)"
                }
                fail(error.localizedDescription)
            }
            beginShutdown()
        }

        await shutdownTask?.value
        if let recorder = historyRecorder {
            let (outcome, end) = historyEnd ?? (.interrupted, .now)
            await recorder.finishSession(outcome, at: end)
            historyRecorder = nil
            historyRevision += 1
        }
        if state != .error { state = .idle }
        self.client = nil
        shutdownTask = nil
        eventTask = nil
        answerRequest = nil
        cancelRequest = nil
        activeGeneration = nil
        cancellationPending = false
    }

    private func apply(_ event: BackendEvent) throws {
        guard event.version == 1 else { throw BackendProtocolError.unsupportedVersion(event.version) }
        if case .ready = event.payload {
            guard sessionId == nil, event.seq == 1 else { throw BackendProtocolError.invalidSequence }
            sessionId = event.sessionId
        }
        guard event.sessionId == sessionId, event.seq == lastSequence + 1, !sawStop else {
            throw BackendProtocolError.invalidSequence
        }
        lastSequence = event.seq

        switch event.payload {
        case .ready:
            if state == .preparing { _ = send(BackendCommand(.start)) }
        case .starting:
            break
        case .started(let session):
            activeModel = session.model
            activeAudioSource = session.audioSource
            if state == .preparing {
                state = .listening
                if historyEnabled, let historyStore, historyRecorder == nil {
                    let entry = HistorySession(id: event.sessionId, startedAt: .now, endedAt: nil,
                                               profile: session.profile, selectedModel: configuration.model.rawValue,
                                               model: session.model, answerStyle: configuration.answerStyle,
                                               strategy: session.strategy, status: .active)
                    historyRecorder = SessionHistoryRecorder(store: historyStore, session: entry) { [weak self] in
                        self?.historyIssue = $0
                    }
                }
            }
        case .stopped(let reason):
            sawStop = true
            historyRecorder?.pauseCheckpoints()
            if historyEnd == nil {
                historyEnd = (reason == "requested" ? .completed : reason == "error" ? .failed : .interrupted, .now)
            }
            if state != .error { state = .stopping }
        case .partial(let value), .final(let value):
            guard let id = event.segmentId else { throw BackendProtocolError.invalidEvent }
            storeSegment(id, value)
        case .detected(let detected):
            historyRecorder?.detected(detected)
            let question = Question(original: detected.text, normalized: nil, segmentIds: detected.segmentIds)
            latestQuestion = question
            deferredQuestion = detected.deferred ? question : nil
            pendingQuestionReplaced = detected.replacesSegmentIds?.isEmpty == false
        case .answerStarted(let answer):
            guard let id = event.generationId else { throw BackendProtocolError.invalidEvent }
            guard state == .listening, seenGenerations.insert(id).inserted else { return }
            activeGeneration = id
            clearInspection()
            if configuration.inspectAnswers { inspectionGeneration = id }
            dismissError()
            answerRequest = nil
            response = ""
            responseCancelled = false
            retrieval = nil
            metrics = nil
            let raw = answer.segmentIds.compactMap { id in segmentIndexes[id].map { transcript[$0].text } }
            let original = latestQuestion?.segmentIds == answer.segmentIds ? latestQuestion?.original : nil
            answerQuestion = Question(original: original ?? raw.joined(separator: "\n"), normalized: nil,
                                      segmentIds: answer.segmentIds)
            if let answerQuestion {
                historyRecorder?.startGeneration(id, origin: answer.origin, original: answerQuestion.original,
                                                 segments: answer.segmentIds)
            }
            if deferredQuestion?.segmentIds == answer.segmentIds { deferredQuestion = nil }
            state = .generating
        case .normalized(let text):
            guard belongsToAnswer(event) else { return }
            if text != answerQuestion?.original { answerQuestion?.normalized = text }
            historyRecorder?.interpreted(text, intents: event.questionIntents)
        case .delta(let piece):
            guard belongsToAnswer(event), !cancellationPending else { return }
            response.append(piece)
            historyRecorder?.append(piece)
        case .retrieval(let result):
            guard belongsToAnswer(event), !cancellationPending else { return }
            retrieval = result
            historyRecorder?.retrieved(result)
        case .metrics(let timing):
            guard belongsToAnswer(event), !cancellationPending else { return }
            metrics = timing
            historyRecorder?.timing(timing)
        case .inspection(let part):
            receiveInspection(part, event: event)
        case .completed:
            finishGeneration(event, status: .completed)
        case .cancelled:
            guard event.generationId == activeGeneration, activeGeneration != nil else { return }
            responseCancelled = true
            finishGeneration(event, status: .cancelled)
        case .failure(let failure):
            handleFailure(event, failure)
        }
    }

    private func clearInspection() {
        inspectionTask?.cancel()
        inspectionTask = nil
        inspectionGeneration = nil
        inspectionData = Data()
        nextInspectionPart = 0
        answerInspection = nil
        inspectionUnavailable = false
    }

    private func receiveInspection(_ part: BackendEvent.InspectionPart, event: BackendEvent) {
        guard configuration.inspectAnswers, let id = inspectionGeneration, id == event.generationId,
              activeGeneration != id, !inspectionUnavailable, answerInspection == nil, inspectionTask == nil else { return }
        guard !part.unavailable, part.index == nextInspectionPart,
              inspectionData.count + part.text.utf8.count <= 1_048_576 else {
            inspectionData = Data()
            inspectionUnavailable = true
            return
        }
        nextInspectionPart += 1
        inspectionData.append(contentsOf: part.text.utf8)
        guard part.final else { return }
        let data = inspectionData
        let displayed = response
        let session = event.sessionId
        inspectionData = Data()
        inspectionTask = Task { [weak self] in
            let report = await Task.detached {
                try? AnswerInspection(data: data, sessionID: session, generationID: id, displayedResponse: displayed)
            }.value
            guard let self, !Task.isCancelled, self.sessionId == session, self.inspectionGeneration == id else { return }
            self.answerInspection = report
            self.inspectionUnavailable = report == nil
            self.inspectionTask = nil
        }
    }

    private func belongsToAnswer(_ event: BackendEvent) -> Bool {
        state == .generating && activeGeneration != nil && event.generationId == activeGeneration
    }

    private func finishGeneration(_ event: BackendEvent, status: HistoryGeneration.Status) {
        guard activeGeneration != nil, event.generationId == activeGeneration else { return }
        historyRecorder?.finishGeneration(status)
        activeGeneration = nil
        cancellationPending = false
        cancelRequest = nil
        if state == .generating { state = .listening }
    }

    private func handleFailure(_ event: BackendEvent, _ failure: BackendEvent.Failure) {
        let code = failure.code
        let diagnosticCode = code.utf8.count <= 64 && code.utf8.allSatisfy {
            (97...122).contains($0) || (48...57).contains($0) || $0 == 95
        } ? code : nil
        if failure.fatal {
            historyRecorder?.pauseCheckpoints()
            historyEnd = (.failed, .now)
            finishGeneration(event, status: .failed)
            failureDiagnostic = diagnosticCode
            fail(failure.message)
            beginShutdown()
        } else if event.generationId == nil || event.generationId == activeGeneration {
            if let requestId = event.requestId {
                if requestId == answerRequest { answerRequest = nil }
                if requestId == cancelRequest {
                    cancelRequest = nil
                    cancellationPending = false
                }
            }
            failureDiagnostic = diagnosticCode
            error = failure.message
            finishGeneration(event, status: .failed)
        }
    }

    private func storeSegment(_ id: String, _ value: BackendEvent.Transcript) {
        let segment = Segment(id: id, text: value.text, timestampMs: value.timestampMs, final: value.final)
        if let index = segmentIndexes[id] {
            if !transcript[index].final { transcript[index] = segment }
        } else {
            segmentIndexes[id] = transcript.count
            transcript.append(segment)
        }
    }

    @discardableResult
    private func send(_ command: BackendCommand) -> Bool {
        do {
            guard let client else { throw BackendLaunchError.commandUnavailable }
            try client.send(command)
            return true
        } catch {
            fail(error.localizedDescription)
            beginShutdown()
            return false
        }
    }

    private func beginShutdown() {
        guard shutdownTask == nil, let client else { return }
        if !sawStop { try? client.send(BackendCommand(.stop)) }
        shutdownTask = Task { await client.shutdown() }
    }

    private func fail(_ message: String) {
        error = message
        state = .error
    }

    private func reset() {
        transcript = []
        segmentIndexes = [:]
        latestQuestion = nil
        answerQuestion = nil
        deferredQuestion = nil
        pendingQuestionReplaced = false
        response = ""
        retrieval = nil
        metrics = nil
        error = nil
        diagnostic = nil
        failureDiagnostic = nil
        activeModel = nil
        activeAudioSource = nil
        responseCancelled = false
        cancellationPending = false
        sessionId = nil
        lastSequence = 0
        sawStop = false
        historyEnd = nil
        historyIssue = nil
        clearInspection()
        seenGenerations.removeAll()
    }
}
