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
            if configuration.translation != oldValue.translation {
                translations.keep(configuration.translation)
                enqueueSelectedTranslations()
                enqueueRecentConversation()
            }
            persistSettings()
        }
    }
    public var textSize = PracticeSettings.defaultTextSize {
        didSet { if textSize != oldValue { persistSettings() } }
    }
    public private(set) var settingsIssue: String?
    public private(set) var historyEnabled = false
    public var historyPausedForProfessionalContext: Bool {
        ProfessionalProfileStore.usesManagedFormat(configuration.candidate) && !configuration.demo
    }
    public private(set) var historyIssue: String?
    public private(set) var historyRevision = 0
    public let historyStore: SessionHistoryStore?
    public private(set) var backendCheck: BackendDiagnostic?
    public private(set) var isCheckingBackend = false
    public private(set) var state: State = .idle
    public private(set) var transcript: [Segment] = []
    public private(set) var liveQuestions: [LiveQuestion] = []
    public private(set) var followLatest = true
    public var questionDraft: String?
    public private(set) var selectedQuestionID: String?
    public var selectedGenerationID: String? { pinnedGenerationID ?? selectedQuestion?.generationIds.last }
    public private(set) var pendingQuestionReplaced = false
    public var latestQuestion: Question? { liveQuestions.last.map { question($0) } }
    public var answerQuestion: Question? {
        guard let generation = selectedGeneration else { return nil }
        return Question(original: generation.original,
                        normalized: generation.interpreted == generation.original ? nil : generation.interpreted,
                        segmentIds: generation.segmentIds)
    }
    public var deferredQuestion: Question? { questionID(deferredQuestionID).map { question($0) } }
    public var response: String { selectedGeneration?.response ?? "" }
    public var retrieval: BackendEvent.Retrieval? { selectedGeneration?.retrieval }
    public var metrics: BackendEvent.Metrics? { selectedGeneration?.metrics }
    public private(set) var sessionCloudMetrics: BackendEvent.CloudMetrics?
    public var answerInspection: AnswerInspection? { selectedGeneration?.inspection }
    public var inspectionUnavailable: Bool { selectedGeneration?.inspectionUnavailable ?? false }
    public var responseCancelled: Bool { selectedGeneration?.status == .cancelled }
    public var selectedQuestion: LiveQuestion? { questionID(selectedQuestionID) }
    public var selectedGeneration: LiveGeneration? { selectedGenerationID.flatMap { liveGenerations[$0] } }
    public var generationsForSelection: [LiveGeneration] {
        selectedQuestion?.generationIds.compactMap { liveGenerations[$0] } ?? []
    }
    public var newerQuestionCount: Int {
        guard let id = selectedQuestionID, let index = questionIndexes[id] else { return 0 }
        return liveQuestions.count - index - 1
    }
    public var canSelectPreviousQuestion: Bool {
        guard let id = selectedQuestionID, let index = questionIndexes[id] else { return false }
        return index > 0
    }
    public var canSelectNextQuestion: Bool { newerQuestionCount > 0 }
    public var isSelectedGenerationActive: Bool {
        guard let id = activeGeneration else { return false }
        return selectedGeneration?.id == id
    }
    public private(set) var error: String?
    public private(set) var diagnostic: String?
    public private(set) var failureDiagnostic: String?
    public private(set) var activeModel: String?
    public private(set) var activeInterviewType: SessionConfiguration.InterviewType?
    public private(set) var activeAudioSource: AudioSourceOption?
    public private(set) var audioSources: [AudioSourceOption] = []
    public private(set) var audioDiscoveryError: String?
    public private(set) var isRefreshingAudio = false
    public private(set) var cancellationPending = false

    @ObservationIgnored private var closingTranslations = false
    @ObservationIgnored private let translations: LiveTranslationQueue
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
    private var activeGeneration: String?
    private var pinnedGenerationID: String?
    private var liveGenerations: [String: LiveGeneration] = [:]
    @ObservationIgnored private var questionIndexes: [String: Int] = [:]
    @ObservationIgnored private var questionsByAnchor: [String: String] = [:]
    private var deferredQuestionID: String?
    private struct InspectionTransfer {
        var data = Data()
        var nextPart = 0
    }
    @ObservationIgnored private var inspectionTransfers: [String: InspectionTransfer] = [:]
    @ObservationIgnored private var inspectionTasks: [String: Task<Void, Never>] = [:]
    private var answerRequest: String?
    @ObservationIgnored private var cancelRequest: String?
    @ObservationIgnored private var sawStop = false
    @ObservationIgnored private var historyRecorder: SessionHistoryRecorder?
    @ObservationIgnored private var historyEnd: (HistorySession.Status, Date)?

    public convenience init(settingsStore: SettingsStore? = nil,
                            historyStore: SessionHistoryStore? = nil,
                            translationService: (any LocalTranslationService)? = nil,
                            factory: @escaping @MainActor (SessionConfiguration) -> any BackendClient) {
        self.init(settingsStore: settingsStore, historyStore: historyStore, factory: factory,
                  discoverAudio: AudioSourceCatalog.discover, translationService: translationService)
    }

    init(settingsStore: SettingsStore? = nil,
         historyStore: SessionHistoryStore? = nil,
         factory: @escaping @MainActor (SessionConfiguration) -> any BackendClient,
         discoverAudio: @escaping @MainActor (URL?) async throws -> [AudioSourceOption],
         diagnoseBackend: @escaping @MainActor (SessionConfiguration) async -> BackendDiagnostic = BackendDiagnostics.check,
         translationService: (any LocalTranslationService)? = nil) {
        translations = LiveTranslationQueue(service: translationService ?? AppleLocalTranslationService())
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

    public func invalidateBackendCheck() { backendCheck = nil }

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

    public func start(cloudSharing: SessionConfiguration.CloudSharing? = nil) {
        guard canStart else { return }
        var launchConfiguration = configuration
        if configuration.provider.isCloud && !configuration.demo {
            guard let cloudSharing, cloudSharing.question else {
                fail(BackendLaunchError.cloudConsentRequired.localizedDescription)
                return
            }
            launchConfiguration.cloudSharing = cloudSharing
        }
        reset()
        state = .preparing
        let client = factory(configuration)
        do {
            let messages = try client.launch(launchConfiguration)
            self.client = client
            eventTask = Task { [weak self] in
                await self?.consume(messages, client: client)
            }
        } catch {
            fail(error.localizedDescription)
        }
    }

    public func selectQuestion(_ id: String) {
        guard questionDraft == nil, let row = questionID(id) else { return }
        followLatest = id == liveQuestions.last?.id
        selectedQuestionID = id
        pinnedGenerationID = followLatest ? nil : row.generationIds.last
        enqueueSelectedTranslations()
    }

    public func selectPreviousQuestion() {
        guard canSelectPreviousQuestion, let id = selectedQuestionID, let index = questionIndexes[id] else { return }
        selectQuestion(liveQuestions[index - 1].id)
    }

    public func selectNextQuestion() {
        guard canSelectNextQuestion, let id = selectedQuestionID, let index = questionIndexes[id] else { return }
        selectQuestion(liveQuestions[index + 1].id)
    }

    public func selectGeneration(_ id: String) {
        guard questionDraft == nil, let row = selectedQuestion, row.generationIds.contains(id) else { return }
        if row.id == liveQuestions.last?.id && id == row.generationIds.last {
            returnToLatest()
        } else {
            followLatest = false
            pinnedGenerationID = id
            enqueueSelectedTranslations()
        }
    }

    public func setFollowLatest(_ enabled: Bool) {
        guard questionDraft == nil else { return }
        if enabled {
            returnToLatest()
        } else if let selectedQuestionID {
            followLatest = false
            pinnedGenerationID = questionID(selectedQuestionID)?.generationIds.last
        }
    }

    public func returnToLatest() {
        guard questionDraft == nil else { return }
        followLatest = true
        selectedQuestionID = liveQuestions.last?.id
        pinnedGenerationID = nil
        enqueueSelectedTranslations()
    }

    public var canEditQuestion: Bool {
        hasSession && !configuration.demo && (state == .listening || state == .generating) && selectedGeneration != nil
    }

    public var isAnswerRequestPending: Bool { answerRequest != nil }

    public var canRegenerate: Bool {
        canEditQuestion && state == .listening && answerRequest == nil
    }

    public var canUseInterpretedQuestion: Bool {
        selectedGeneration?.provenance == nil && selectedGeneration?.interpreted != nil
    }

    public var validQuestionDraft: Bool {
        guard let draft = questionDraft else { return false }
        return !draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
            draft.utf8.count <= 2048 && !draft.utf8.contains(0)
    }

    public func editQuestion() {
        guard canEditQuestion, let generation = selectedGeneration, questionDraft == nil else { return }
        followLatest = false
        pinnedGenerationID = generation.id
        questionDraft = generation.questionUsed
    }

    public func cancelQuestionEdit() {
        if !isAnswerRequestPending { questionDraft = nil }
    }

    public func restoreOriginalQuestion() {
        if questionDraft != nil { questionDraft = selectedQuestion?.original }
    }

    public func regenerateAnswer(using source: QuestionSource) {
        guard canRegenerate, let generation = selectedGeneration else { return }
        let correction: String?
        switch source {
        case .original:
            correction = nil
        case .interpreted:
            guard canUseInterpretedQuestion else { return }
            correction = nil
        case .corrected:
            if validQuestionDraft {
                correction = questionDraft
            } else if questionDraft == nil, generation.provenance?.source == .corrected {
                correction = generation.provenance?.inputText
            } else { return }
        }
        let command = BackendCommand(.regenerate, regeneration: .init(generationId: generation.id, source: source,
                                                                        correction: correction))
        followLatest = false
        pinnedGenerationID = generation.id
        answerRequest = command.requestId
        dismissError()
        if !send(command) { answerRequest = nil }
    }

    public var translationAvailability: TranslationAvailability { translations.availability }

    public func refreshTranslationResources() async {
        guard configuration.translation.enabled else { return }
        await translations.refresh(for: configuration.translation.target)
        if translationAvailability == .installed {
            enqueueSelectedTranslations(retry: true)
            enqueueRecentConversation(retry: true)
        }
    }

    /// The translation of one final transcript segment. Partials are never translated.
    public func conversationTranslation(for segmentID: String) -> LiveTranslationState {
        guard let key = conversationKey(segmentID) else { return .idle }
        return translations.state(for: key)
    }

    public func retryConversationTranslation(_ segmentID: String) {
        guard let index = segmentIndexes[segmentID] else { return }
        enqueueConversation(transcript[index], retry: true)
    }

    /// Any generation of this session, for the conversation view. Does not change the selection.
    public func generation(_ id: String) -> LiveGeneration? { liveGenerations[id] }

    public func answerTranslation(for generationID: String) -> LiveTranslationState {
        guard configuration.translation.includes(.answer), let generation = liveGenerations[generationID],
              let key = translationKey(generation, part: .answer) else { return .idle }
        return translations.state(for: key)
    }

    private func conversationKey(_ segmentID: String) -> LiveTranslationQueue.Key? {
        guard configuration.translation.includes(.conversation), let sessionId else { return nil }
        return .init(session: sessionId, question: segmentID, generation: "", part: .conversation,
                     target: configuration.translation.target)
    }

    private func enqueueConversation(_ segment: Segment, retry: Bool = false) {
        guard !closingTranslations, segment.final, let key = conversationKey(segment.id) else { return }
        translations.enqueue(key, source: segment.text, selected: false, retry: retry)
    }

    /// When translation is turned on mid-session, catch up on the last few lines only.
    private func enqueueRecentConversation(retry: Bool = false) {
        for segment in transcript.filter(\.final).suffix(8) { enqueueConversation(segment, retry: retry) }
    }

    public func translationState(for part: TranslationPart) -> LiveTranslationState {
        guard configuration.translation.includes(part), let generation = selectedGeneration,
              let key = translationKey(generation, part: part) else { return .idle }
        return translations.state(for: key)
    }

    public func requestTranslation(of part: TranslationPart) {
        if let generation = selectedGeneration { enqueueTranslation(generation, part: part, retry: true) }
    }

    public func releaseTranslations() {
        closingTranslations = true
        translations.reset()
    }

    private func enqueueSelectedTranslations(retry: Bool = false) {
        guard let generation = selectedGeneration else { return }
        for part in TranslationPart.allCases { enqueueTranslation(generation, part: part, retry: retry) }
    }

    private func translationKey(_ generation: LiveGeneration, part: TranslationPart) -> LiveTranslationQueue.Key? {
        guard let sessionId else { return nil }
        return .init(session: sessionId, question: generation.questionId, generation: generation.id,
                     part: part, target: configuration.translation.target)
    }

    private func enqueueTranslation(_ generation: LiveGeneration, part: TranslationPart, retry: Bool = false) {
        guard !closingTranslations, configuration.translation.includes(part),
              let key = translationKey(generation, part: part) else { return }
        let source: String
        switch part {
        case .question:
            guard generation.interpreted != nil || generation.status != .generating else { return }
            source = generation.questionUsed
        case .answer:
            guard generation.status == .completed else { return }
            source = generation.response
        case .conversation:
            return
        }
        translations.enqueue(key, source: source, selected: generation.id == selectedGenerationID, retry: retry)
    }

    public func requestAnswer() {
        guard canRequest, questionDraft == nil else { return }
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
        closeLiveQuestions()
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
        if event.sessionId == sessionId, event.seq <= lastSequence { return }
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
            activeInterviewType = session.interviewType ?? .mixed
            activeAudioSource = session.audioSource
            if state == .preparing {
                state = .listening
                if historyEnabled, !historyPausedForProfessionalContext, let historyStore, historyRecorder == nil {
                    let entry = HistorySession(id: event.sessionId, startedAt: .now, endedAt: nil,
                                               profile: session.profile, selectedModel: configuration.generationModel,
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
            let index = upsertQuestion(
                id: detected.questionId, segments: detected.segmentIds, original: detected.text,
                timestamp: detected.timestampMs, kind: detected.kind
            )
            let row = liveQuestions[index]
            historyRecorder?.detected(row)
            pendingQuestionReplaced = false
            if let segments = detected.replacesSegmentIds, !segments.isEmpty {
                for oldIndex in liveQuestions.indices where oldIndex != index && liveQuestions[oldIndex].status == .pending {
                    if let anchor = liveQuestions[oldIndex].segmentIds.first, segments.contains(anchor) {
                        liveQuestions[oldIndex].status = .cancelled
                        liveQuestions[oldIndex].terminalMessage = "Replaced before generation"
                        pendingQuestionReplaced = true
                    }
                }
            }
            if row.status == .pending {
                deferredQuestionID = detected.deferred ? row.id : nil
            }
        case .answerStarted(let answer):
            guard let id = event.generationId else { throw BackendProtocolError.invalidEvent }
            guard state == .listening, liveGenerations[id] == nil else { return }
            let existing = questionIndex(id: answer.questionId, segments: answer.segmentIds)
            let original = answer.original ?? existing.map { liveQuestions[$0].original }
                ?? answer.segmentIds.compactMap { id in segmentIndexes[id].map { transcript[$0].text } }.joined(separator: "\n")
            let index = upsertQuestion(
                id: answer.questionId, segments: answer.segmentIds, original: original, timestamp: answer.timestampMs
            )
            let rowID = liveQuestions[index].id
            let generation = LiveGeneration(id: id, questionId: rowID, segmentIds: answer.segmentIds,
                                            original: original, origin: answer.origin, inspect: configuration.inspectAnswers,
                                            provenance: answer.provenance, configuration: answer.configuration)
            liveGenerations[id] = generation
            liveQuestions[index].generationIds.append(id)
            liveQuestions[index].status = .generating
            liveQuestions[index].terminalMessage = nil
            activeGeneration = id
            if followLatest && selectedQuestionID != rowID && rowID == liveQuestions.last?.id { returnToLatest() }
            dismissError()
            if let requestID = event.requestId, requestID == answerRequest {
                if answer.provenance != nil && selectedQuestionID == rowID {
                    questionDraft = nil
                    if !followLatest { pinnedGenerationID = id }
                }
                answerRequest = nil
            } else if event.requestId == nil && answer.origin == "manual" {
                answerRequest = nil
            }
            historyRecorder?.startGeneration(generation, question: liveQuestions[index])
            if deferredQuestionID == rowID { deferredQuestionID = nil }
            state = .generating
        case .normalized(let text):
            guard let generation = receivingGeneration(event) else { return }
            generation.interpreted = text
            generation.intents = event.questionIntents ?? []
            historyRecorder?.interpreted(text, intents: event.questionIntents)
            enqueueTranslation(generation, part: .question)
        case .delta(let piece):
            guard let generation = receivingGeneration(event), !cancellationPending else { return }
            generation.response.append(piece)
            historyRecorder?.responseChanged()
        case .retrieval(let result):
            guard let generation = receivingGeneration(event), !cancellationPending else { return }
            generation.retrieval = result
            historyRecorder?.retrieved(result)
        case .metrics(let timing):
            guard let generation = receivingGeneration(event), !cancellationPending || timing.cloud != nil else { return }
            if let cloud = timing.cloud { sessionCloudMetrics = cloud }
            generation.metrics = timing
            historyRecorder?.timing(timing)
        case .inspection(let part):
            receiveInspection(part, event: event)
        case .completed:
            finishGeneration(event, status: .completed, historyStatus: .completed)
        case .cancelled:
            finishGeneration(event, status: .cancelled, historyStatus: .cancelled)
        case .failure(let failure):
            handleFailure(event, failure)
        }
    }

    private func questionIndex(id: String?, segments: [String]) -> Int? {
        if let id { return questionIndexes[id] }
        guard let anchor = segments.first, let id = questionsByAnchor[anchor] else { return nil }
        return questionIndexes[id]
    }

    private func questionID(_ id: String?) -> LiveQuestion? {
        guard let id, let index = questionIndexes[id] else { return nil }
        return liveQuestions[index]
    }

    private func question(_ row: LiveQuestion) -> Question {
        let text = row.generationIds.last.flatMap { liveGenerations[$0]?.interpreted }
        return Question(original: row.original, normalized: text == row.original ? nil : text, segmentIds: row.segmentIds)
    }

    private func upsertQuestion(id: String?, segments: [String], original: String,
                                timestamp: Int?, kind: String? = nil) -> Int {
        if let index = questionIndex(id: id, segments: segments) {
            if liveQuestions[index].generationIds.isEmpty {
                liveQuestions[index].original = original
                liveQuestions[index].segmentIds = segments
                if let kind { liveQuestions[index].kind = kind }
                if liveQuestions[index].timestampMs == nil { liveQuestions[index].timestampMs = timestamp }
            }
            return index
        }
        let first = segments.first
        let questionID = id ?? UUID().uuidString
        let time = timestamp ?? first.flatMap { segmentIndexes[$0].map { transcript[$0].timestampMs } }
        let index = liveQuestions.count
        questionIndexes[questionID] = index
        if let first { questionsByAnchor[first] = questionID }
        liveQuestions.append(LiveQuestion(
            id: questionID, segmentIds: segments, original: original, timestampMs: time, kind: kind
        ))
        // While an answer streams, stay on it; the deferred question is followed when its answer starts.
        if followLatest && activeGeneration == nil { returnToLatest() }
        return index
    }

    private func clearInspection() {
        for task in inspectionTasks.values { task.cancel() }
        inspectionTasks.removeAll()
        inspectionTransfers.removeAll()
        for generation in liveGenerations.values {
            generation.inspection = nil
            generation.inspectionUnavailable = false
            generation.inspectionExpected = false
        }
    }

    private func receiveInspection(_ part: BackendEvent.InspectionPart, event: BackendEvent) {
        guard configuration.inspectAnswers, let id = event.generationId, activeGeneration != id,
              let generation = liveGenerations[id], generation.inspectionExpected,
              !generation.inspectionUnavailable, generation.inspection == nil, inspectionTasks[id] == nil else { return }
        var transfer = inspectionTransfers.removeValue(forKey: id) ?? InspectionTransfer()
        guard !part.unavailable, part.index == transfer.nextPart,
              transfer.data.count + part.text.utf8.count <= 1_048_576 else {
            generation.inspectionUnavailable = true
            return
        }
        transfer.data.append(contentsOf: part.text.utf8)
        if !part.final {
            transfer.nextPart += 1
            inspectionTransfers[id] = transfer
            return
        }
        let data = transfer.data
        let displayed = generation.response
        let session = event.sessionId
        inspectionTasks[id] = Task { [weak self, weak generation] in
            let report = await Task.detached {
                try? AnswerInspection(data: data, sessionID: session, generationID: id, displayedResponse: displayed)
            }.value
            guard let self, let generation, !Task.isCancelled, self.sessionId == session,
                  generation.inspectionExpected else { return }
            generation.inspection = report
            generation.inspectionUnavailable = report == nil
            self.inspectionTasks[id] = nil
        }
    }

    private func receivingGeneration(_ event: BackendEvent) -> LiveGeneration? {
        guard state == .generating, let id = event.generationId, id == activeGeneration else { return nil }
        return liveGenerations[id]
    }

    private func finishGeneration(_ event: BackendEvent, status: LiveQuestionStatus,
                                  historyStatus: HistoryGeneration.Status, failure: String? = nil) {
        guard let id = activeGeneration, event.generationId == id, let generation = liveGenerations[id] else { return }
        generation.status = status
        enqueueTranslation(generation, part: .question)
        enqueueTranslation(generation, part: .answer)
        generation.failure = failure
        if let index = questionIndexes[generation.questionId] {
            liveQuestions[index].status = status
        }
        historyRecorder?.finishGeneration(historyStatus)
        activeGeneration = nil
        cancellationPending = false
        cancelRequest = nil
        if state == .generating { state = .listening }
    }

    private func closeLiveQuestions() {
        if let id = activeGeneration, let generation = liveGenerations[id] {
            generation.status = state == .error ? .failed : .cancelled
            generation.failure = state == .error ? error : nil
            if let index = questionIndexes[generation.questionId] { liveQuestions[index].status = generation.status }
        }
        for index in liveQuestions.indices where liveQuestions[index].status == .pending {
            liveQuestions[index].status = .cancelled
            liveQuestions[index].terminalMessage = "Session ended before generation"
        }
        for id in inspectionTransfers.keys {
            liveGenerations[id]?.inspectionUnavailable = true
        }
        inspectionTransfers.removeAll()
        deferredQuestionID = nil
        questionDraft = nil
    }

    private func handleFailure(_ event: BackendEvent, _ failure: BackendEvent.Failure) {
        let code = failure.code
        let diagnosticCode = code.utf8.count <= 64 && code.utf8.allSatisfy {
            (97...122).contains($0) || (48...57).contains($0) || $0 == 95
        } ? code : nil
        if failure.fatal {
            historyRecorder?.pauseCheckpoints()
            historyEnd = (.failed, .now)
            finishGeneration(event, status: .failed, historyStatus: .failed, failure: failure.message)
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
            finishGeneration(event, status: .failed, historyStatus: .failed, failure: failure.message)
        }
    }

    private func storeSegment(_ id: String, _ value: BackendEvent.Transcript) {
        let segment = Segment(id: id, text: value.text, timestampMs: value.timestampMs, final: value.final)
        if let index = segmentIndexes[id] {
            guard !transcript[index].final else { return }
            transcript[index] = segment
        } else {
            segmentIndexes[id] = transcript.count
            transcript.append(segment)
        }
        // Only stable text is translated, once per segment, independently of question detection.
        enqueueConversation(segment)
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
        translations.reset()
        closingTranslations = false
        transcript = []
        segmentIndexes = [:]
        clearInspection()
        liveQuestions.removeAll()
        liveGenerations.removeAll()
        questionIndexes.removeAll()
        questionsByAnchor.removeAll()
        deferredQuestionID = nil
        pendingQuestionReplaced = false
        questionDraft = nil
        returnToLatest()
        error = nil
        diagnostic = nil
        failureDiagnostic = nil
        activeModel = nil
        sessionCloudMetrics = nil
        activeInterviewType = nil
        activeAudioSource = nil
        cancellationPending = false
        sessionId = nil
        lastSequence = 0
        sawStop = false
        historyEnd = nil
        historyIssue = nil
    }
}
