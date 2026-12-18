import AppKit
import InterviewCopilotCore
import SwiftUI

struct PracticeView: View {
    @Bindable var model: SessionViewModel
    @State private var showAudioHelp = false
    @State private var showHistory = false
    @State private var showProfessionalProfile = false
    @State private var showJobDescription = false
    let professionalProfileStore: ProfessionalProfileStore
    let jobDescriptionStore: JobDescriptionStore

    init(model: SessionViewModel, professionalProfileStore: ProfessionalProfileStore = .init(),
         jobDescriptionStore: JobDescriptionStore = .init()) {
        self.model = model
        self.professionalProfileStore = professionalProfileStore
        self.jobDescriptionStore = jobDescriptionStore
    }

    var body: some View {
        NavigationSplitView {
            SidebarView(model: model)
        } detail: {
            if showHistory, let store = model.historyStore {
                HistoryView(model: model, store: store)
            } else {
                practice
            }
        }
        .sheet(isPresented: $showProfessionalProfile) {
            ProfessionalProfileEditor(model: model, store: professionalProfileStore)
        }
        .sheet(isPresented: $showJobDescription) {
            JobDescriptionEditor(model: model, store: jobDescriptionStore)
        }
        .toolbar {
            Button("Job Description", systemImage: "doc.text") { showJobDescription = true }
                .disabled(model.hasSession || model.configuration.demo)
                .accessibilityIdentifier("open-job-description")
            Button("My Professional Profile", systemImage: "person.text.rectangle") {
                showProfessionalProfile = true
            }
            .disabled(model.hasSession || model.configuration.demo)
            .accessibilityIdentifier("open-professional-profile")
            if model.historyStore != nil {
                Button(showHistory ? "Practice" : "History", systemImage: showHistory ? "waveform" : "clock.arrow.circlepath") {
                    showHistory.toggle()
                }
            }
        }
        .navigationSplitViewStyle(.balanced)
    }

    private var practice: some View {
        VStack(alignment: .leading, spacing: 12) {
            header
            if let error = model.error {
                errorBanner(error)
            } else if model.state == .preparing || model.state == .stopping {
                ProgressView().controlSize(.small).accessibilityLabel(model.state.rawValue)
            }
            HSplitView {
                VStack(spacing: 0) {
                    if !model.liveQuestions.isEmpty {
                        LiveQuestionNavigation(model: model)
                        Divider()
                    }
                    ConversationView(model: model)
                }
                .frame(minWidth: 200, idealWidth: 265)
                AnswerView(model: model)
                    .frame(minWidth: 270)
            }
            if let metrics = model.metrics {
                TimingView(metrics: metrics)
            }
            if let cloud = model.sessionCloudMetrics {
                Text("Session estimate \(estimatedUSD(cloud.sessionEstimatedCostUsd)) · \(cloud.pricedCalls)/\(cloud.calls) priced · \(cloud.calls)/\(cloud.callLimit) calls")
                    .font(.caption).foregroundStyle(.secondary)
            }
        }
        .padding(16)
        .background(.background)
    }

    private var header: some View {
        HStack(spacing: 10) {
            Image(systemName: model.state == .generating ? "text.bubble" : "waveform")
                .font(.title2)
                .foregroundStyle(statusColor)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 3) {
                Text(model.state.rawValue)
                    .font(.title2.weight(.semibold))
                    .accessibilityAddTraits(.isHeader)
                if let modelId = model.activeModel {
                    Text(model.configuration.demo ? "Demo · \(modelId)" : modelId)
                        .font(.caption)
                        .foregroundStyle(.secondary)
                } else {
                    Text("Interview practice")
                        .font(.caption)
                        .foregroundStyle(.secondary)
                }
                if model.hasSession && !model.configuration.demo {
                    if let type = model.activeInterviewType {
                        Text(type.title).font(.caption).foregroundStyle(.secondary)
                            .accessibilityIdentifier("active-interview-type")
                    }
                    if let source = model.activeAudioSource {
                        Label(source.name, systemImage: "speaker.wave.2")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                    }
                }
            }
            Spacer()
            ControlGroup {
                Button { adjustText(-1) } label: { Image(systemName: "textformat.size.smaller") }
                    .disabled(model.textSize <= PracticeSettings.textSizeRange.lowerBound)
                    .help("Decrease text size")
                    .accessibilityLabel("Decrease text size")
                Button { adjustText(1) } label: { Image(systemName: "textformat.size.larger") }
                    .disabled(model.textSize >= PracticeSettings.textSizeRange.upperBound)
                    .help("Increase text size")
                    .accessibilityLabel("Increase text size")
            }
            Button { showAudioHelp.toggle() } label: {
                Label("Audio Access", systemImage: "lock.shield")
            }
            .popover(isPresented: $showAudioHelp, arrowEdge: .bottom) {
                VStack(alignment: .leading, spacing: 10) {
                    Text("System audio permission").font(.headline)
                    Text("If audio is missing, open System Settings → Privacy & Security → Screen & System Audio Recording and grant access to Interview Copilot or the launcher shown by macOS. Then restart the session.")
                    Button("Open Privacy Settings") { openPrivacySettings() }
                }
                .padding()
                .frame(width: 310)
            }
        }
    }

    private var statusColor: Color {
        switch model.state {
        case .listening: .green
        case .generating: .accentColor
        case .error: .red
        default: .secondary
        }
    }

    private func adjustText(_ amount: Double) {
        let range = PracticeSettings.textSizeRange
        model.textSize = min(range.upperBound, max(range.lowerBound, model.textSize + amount))
    }

    private func errorBanner(_ message: String) -> some View {
        HStack(alignment: .top, spacing: 8) {
            Image(systemName: "exclamationmark.triangle.fill")
                .foregroundStyle(.orange)
                .accessibilityHidden(true)
            VStack(alignment: .leading, spacing: 4) {
                Text(message).font(.callout)
                if let diagnostic = model.failureDiagnostic {
                    Text(diagnostic).font(.caption).foregroundStyle(.secondary).textSelection(.enabled)
                }
            }
            Spacer()
            Button("Dismiss", systemImage: "xmark", action: model.dismissError)
                .labelStyle(.iconOnly)
                .buttonStyle(.plain)
        }
        .padding(10)
        .background(.orange.opacity(0.10), in: .rect(cornerRadius: 8))
    }

    private func openPrivacySettings() {
        guard let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture") else {
            return
        }
        NSWorkspace.shared.open(url)
    }
}

private struct LiveQuestionNavigation: View {
    let model: SessionViewModel

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack {
                Text("Live questions").font(.headline).accessibilityAddTraits(.isHeader)
                Spacer()
                Button("Previous question", systemImage: "chevron.up", action: model.selectPreviousQuestion)
                    .labelStyle(.iconOnly)
                    .help("Previous question")
                    .disabled(!model.canSelectPreviousQuestion)
                Button("Next question", systemImage: "chevron.down", action: model.selectNextQuestion)
                    .labelStyle(.iconOnly)
                    .help("Next question")
                    .disabled(!model.canSelectNextQuestion)
            }
            ScrollViewReader { reader in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 4) {
                        ForEach(model.liveQuestions) { row in
                            let selected = model.selectedQuestionID == row.id
                            Button { model.selectQuestion(row.id) } label: {
                                VStack(alignment: .leading, spacing: 3) {
                                    Text(row.original).lineLimit(2)
                                    HStack {
                                        if let time = row.timestampMs {
                                            Text(elapsedTime(time)).monospacedDigit()
                                        }
                                        Text(row.status.rawValue.capitalized)
                                    }
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                                }
                                .padding(6)
                                .frame(maxWidth: .infinity, alignment: .leading)
                                .background(selected ? Color.accentColor.opacity(0.14) : Color.clear,
                                            in: .rect(cornerRadius: 5))
                                .contentShape(Rectangle())
                            }
                            .buttonStyle(.plain)
                            .accessibilityAddTraits(selected ? .isSelected : [])
                            .accessibilityIdentifier("live-question-\(row.id)")
                            .id(row.id)
                        }
                    }
                }
                .frame(maxHeight: 140)
                .defaultScrollAnchor(.top, for: .alignment)
                .onChange(of: model.selectedQuestionID, initial: true) { _, id in
                    if let id { reader.scrollTo(id) }
                }
            }
            // Explicit Binding setters avoid an IRGen crash in Swift 6.3.3.
            Toggle("Follow Latest", isOn: Binding(
                get: { model.followLatest },
                set: { enabled in model.setFollowLatest(enabled) }
            ))
            .font(.caption)
            if !model.followLatest {
                if model.newerQuestionCount > 0 {
                    Text("\(model.newerQuestionCount) newer questions")
                        .font(.caption).foregroundStyle(.secondary)
                }
                Button("Return to Latest", systemImage: "arrow.down.to.line", action: model.returnToLatest)
                    .controlSize(.small)
                    .accessibilityIdentifier("return-to-latest")
            }
        }
        .disabled(model.questionDraft != nil)
        .padding(10)
    }
}

private func elapsedTime(_ milliseconds: Int) -> String {
    let seconds = max(milliseconds, 0) / 1000
    return String(format: "%02d:%02d", seconds / 60, seconds % 60)
}

/// What the interviewer says, in order: each final line with its translation below it, questions marked,
/// and the suggested answer after the question that produced it. Translation never triggers an answer.
private struct ConversationView: View {
    let model: SessionViewModel

    var body: some View {
        let questions = Dictionary(grouping: model.liveQuestions.filter { $0.segmentIds.last != nil },
                                   by: { $0.segmentIds.last! })
        let questionSegments = Set(model.liveQuestions.flatMap(\.segmentIds))
        VStack(alignment: .leading, spacing: 8) {
            Label("Conversation", systemImage: "waveform")
                .font(.headline)
                .accessibilityAddTraits(.isHeader)
            if model.transcript.isEmpty {
                ContentUnavailableView("Waiting for audio", systemImage: "waveform",
                                       description: Text("Play a question in English through system audio."))
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 12) {
                        ForEach(model.transcript) { segment in
                            if !segment.text.isEmpty {
                                ConversationLine(model: model, segment: segment,
                                                 isQuestion: questionSegments.contains(segment.id))
                                ForEach(questions[segment.id] ?? []) { question in
                                    SuggestedAnswerRow(model: model, question: question)
                                }
                            }
                        }
                    }
                    .textSelection(.enabled)
                }
                .defaultScrollAnchor(.bottom, for: .sizeChanges)
                .defaultScrollAnchor(.top, for: .alignment)
                .accessibilityIdentifier("conversation-transcript")
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }
}

private struct ConversationLine: View {
    let model: SessionViewModel
    let segment: SessionViewModel.Segment
    let isQuestion: Bool

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            HStack {
                Text(elapsedTime(segment.timestampMs)).monospacedDigit()
                if !segment.final { Text("Partial") }
                if isQuestion {
                    Label("Question detected", systemImage: "questionmark.bubble")
                        .foregroundStyle(.tint)
                }
            }
            .font(.caption2)
            .foregroundStyle(.secondary)
            Text(verbatim: segment.text)
                .font(.system(size: model.textSize))
                .foregroundStyle(segment.final ? .primary : .secondary)
            if segment.final {
                ConversationTranslation(state: model.conversationTranslation(for: segment.id),
                                        size: model.textSize) {
                    model.retryConversationTranslation(segment.id)
                }
                .accessibilityIdentifier("conversation-translation-\(segment.id)")
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }
}

private struct SuggestedAnswerRow: View {
    let model: SessionViewModel
    let question: LiveQuestion

    var body: some View {
        if let id = question.generationIds.last, let generation = model.generation(id), !generation.response.isEmpty {
            VStack(alignment: .leading, spacing: 4) {
                HStack {
                    Label("Suggested answer", systemImage: "text.bubble")
                    Spacer()
                    if model.selectedQuestionID != question.id {
                        Button("Open") { model.selectQuestion(question.id) }
                            .buttonStyle(.link)
                            .disabled(model.questionDraft != nil)
                    }
                }
                .font(.caption2)
                .foregroundStyle(.secondary)
                Text(verbatim: generation.response)
                    .font(.system(size: model.textSize * 0.92))
                    .lineLimit(4)
                ConversationTranslation(state: model.answerTranslation(for: id), size: model.textSize * 0.92,
                                        lineLimit: 4, retry: nil)
            }
            .padding(8)
            .background(.quaternary.opacity(0.5), in: .rect(cornerRadius: 6))
        }
    }
}

/// The Portuguese line under its English source: smaller, secondary, tied by a thin rule.
private struct ConversationTranslation: View {
    let state: LiveTranslationState
    let size: Double
    var lineLimit: Int? = nil
    let retry: (() -> Void)?

    var body: some View {
        switch state {
        case .ready(let text, _):
            HStack(alignment: .top, spacing: 8) {
                Capsule().fill(.tint.opacity(0.5)).frame(width: 2)
                Text(verbatim: text)
                    .font(.system(size: size * 0.88))
                    .foregroundStyle(.secondary)
                    .lineLimit(lineLimit)
            }
            .fixedSize(horizontal: false, vertical: true)
        case .failed(let issue):
            HStack {
                Text(issue.message).font(.caption2).foregroundStyle(.secondary)
                if let retry { Button("Retry", action: retry).buttonStyle(.link).font(.caption2) }
            }
        case .queued, .translating:
            Text("Translating…").font(.caption2).foregroundStyle(.tertiary)
        case .idle:
            EmptyView()
        }
    }
}

private struct AnswerView: View {
    let model: SessionViewModel
    @State private var showTranslations = true

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Label("Suggestion", systemImage: "text.bubble")
                    .font(.headline)
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                Button("Request", systemImage: "sparkle", action: model.requestAnswer)
                    .disabled(!model.canRequest || model.questionDraft != nil)
                    .keyboardShortcut(.return, modifiers: [.command])
                Button("Cancel", systemImage: "stop.circle", action: model.cancelAnswer)
                    .labelStyle(.iconOnly)
                    .disabled(!model.canCancel)
                    .help("Cancel generation")
                if model.configuration.translation.enabled {
                    Button(showTranslations ? "Hide Translations" : "Show Translations",
                           systemImage: "translate") { showTranslations.toggle() }
                        .labelStyle(.iconOnly)
                        .help(showTranslations ? "Hide translations" : "Show translations")
                        .accessibilityIdentifier("toggle-live-translations")
                }
                Button("Copy English", systemImage: "doc.on.doc", action: copy)
                    .labelStyle(.iconOnly)
                    .disabled(model.response.isEmpty)
                    .help("Copy English")
            }
            if model.canEditQuestion && model.questionDraft == nil {
                HStack {
                    Button("Edit Question", action: model.editQuestion)
                        .accessibilityIdentifier("edit-live-question")
                    Menu("Regenerate Answer") {
                        Button("Use Original") { model.regenerateAnswer(using: .original) }
                        Button("Use Interpreted") { model.regenerateAnswer(using: .interpreted) }
                            .disabled(!model.canUseInterpretedQuestion)
                        if model.selectedGeneration?.provenance?.source == .corrected {
                            Button("Use Correction") { model.regenerateAnswer(using: .corrected) }
                        }
                    }
                    .disabled(!model.canRegenerate)
                }
                if model.isAnswerRequestPending {
                    Text("Waiting for the backend to start the answer.")
                        .font(.caption).foregroundStyle(.secondary)
                } else if !model.canRegenerate {
                    Text("Wait for the current answer or cancel it before regenerating.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            if model.questionDraft != nil {
                VStack(alignment: .leading) {
                    TextEditor(text: Binding(get: { model.questionDraft ?? "" }, set: { model.questionDraft = $0 }))
                        .frame(height: 75)
                        .border(.secondary.opacity(0.35))
                        .accessibilityLabel("Question correction")
                        .accessibilityIdentifier("live-question-correction")
                        .disabled(model.isAnswerRequestPending)
                    HStack {
                        Button("Restore Original", action: model.restoreOriginalQuestion)
                        Button("Cancel", action: model.cancelQuestionEdit)
                        Spacer()
                        Button("Regenerate Answer") { model.regenerateAnswer(using: .corrected) }
                            .accessibilityIdentifier("submit-live-question-correction")
                            .disabled(!model.canRegenerate || !model.validQuestionDraft)
                    }
                    .disabled(model.isAnswerRequestPending)
                    if model.isAnswerRequestPending {
                        Text("Waiting for the backend to start the answer.")
                            .font(.caption).foregroundStyle(.secondary)
                    } else if !model.canRegenerate {
                        Text("Keep editing while the current answer runs, or cancel the generation above.")
                            .font(.caption).foregroundStyle(.secondary)
                    } else if !model.validQuestionDraft {
                        Text("Enter a question of up to 2,048 UTF-8 bytes.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
            }
            if model.generationsForSelection.count > 1 {
                Picker("Generation", selection: Binding(
                    get: { model.selectedGeneration?.id ?? "" },
                    set: { id in model.selectGeneration(id) }
                )) {
                    ForEach(Array(model.generationsForSelection.enumerated()), id: \.element.id) { index, item in
                        Text("Version \(index + 1) · \(item.status.rawValue.capitalized)").tag(item.id)
                    }
                }
                .disabled(model.questionDraft != nil)
            }
            if model.isSelectedGenerationActive && model.cancellationPending {
                ProgressView("Cancelling…").controlSize(.small)
            } else if model.responseCancelled {
                Text("Generation cancelled").font(.caption).foregroundStyle(.secondary)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    if let row = model.selectedQuestion {
                        GroupBox {
                            VStack(alignment: .leading, spacing: 10) {
                                questionLine("Original", model.answerQuestion?.original ?? row.original)
                                if let generation = model.selectedGeneration {
                                    if generation.provenance == nil, let normalized = model.answerQuestion?.normalized {
                                        questionLine("Automatically Interpreted", normalized)
                                    }
                                    if let provenance = generation.provenance, provenance.source == .corrected {
                                        questionLine("Manual Correction", provenance.inputText)
                                    }
                                    if generation.interpreted != nil || generation.provenance != nil {
                                        questionLine(generation.interpreted == nil ? "Generation Input" : "Question Used",
                                                     generation.questionUsed)
                                    }
                                    if showTranslations, model.configuration.translation.includes(.question),
                                       generation.interpreted != nil || generation.status != .generating {
                                        LiveTranslationPanel(model: model, part: .question)
                                    }
                                }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                        } label: {
                            Label("Question", systemImage: "questionmark.bubble")
                        }
                        .accessibilityIdentifier("selected-live-question")
                        if let failure = model.selectedGeneration?.failure ?? row.terminalMessage {
                            Text(failure).font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    let showsAnswerTranslation = showTranslations && model.configuration.translation.includes(.answer)
                        && model.selectedGeneration?.status == .completed && !model.response.isEmpty
                    // A ready translation replaces the English block with interleaved English/Portuguese lines.
                    let interleaved = showsAnswerTranslation && model.translationState(for: .answer).text != nil
                    if model.response.isEmpty {
                        Text(model.isSelectedGenerationActive ? "Waiting for the first token…" :
                             (model.selectedQuestion?.status == .pending ? "Waiting for generation…" : "No suggestion yet."))
                            .foregroundStyle(.secondary)
                    } else if !interleaved {
                        Text(model.response)
                            .accessibilityIdentifier("selected-live-answer")
                            .font(.system(size: model.textSize))
                            .lineSpacing(6)
                            .frame(maxWidth: .infinity, alignment: .leading)
                    }
                    if interleaved {
                        LiveTranslationPanel(model: model, part: .answer)
                    } else if showsAnswerTranslation {
                        GroupBox("Answer translation") {
                            LiveTranslationPanel(model: model, part: .answer)
                        }
                    }
                    if let result = model.retrieval {
                        sources(result)
                    }
                    AnswerInspectorView(model: model)
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .textSelection(.enabled)
            }
        }
        .padding(12)
        .frame(maxHeight: .infinity, alignment: .topLeading)
    }

    private func questionLine(_ label: String, _ text: String) -> some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(.caption).foregroundStyle(.secondary)
            Text(text).font(.system(size: model.textSize))
        }
        .accessibilityElement(children: .combine)
    }

    private func sources(_ result: BackendEvent.Retrieval) -> some View {
        DisclosureGroup("Technical sources · \(result.chunksUsed)/\(result.chunksRetrieved) used") {
            VStack(alignment: .leading, spacing: 7) {
                Text(result.fallback ? "\(result.strategy) · fallback" : result.strategy)
                    .font(.caption)
                    .foregroundStyle(.secondary)
                if let items = result.sources, !items.isEmpty {
                    ForEach(items) { source in
                        VStack(alignment: .leading, spacing: 2) {
                            Text(source.title)
                            Text([source.section, source.category, source.used ? "Used in prompt" : "Retrieved"]
                                .filter { !$0.isEmpty }.joined(separator: " · "))
                                .font(.caption)
                                .foregroundStyle(.secondary)
                            if model.metrics?.citedSourceIds?.contains(source.chunkId) == true {
                                Text("Cited by model · support unverified")
                                    .font(.caption)
                                    .foregroundStyle(.secondary)
                            }
                        }
                        .accessibilityElement(children: .combine)
                    }
                } else if result.chunksRetrieved > 0 {
                    Text("This backend provided source counts.").font(.caption).foregroundStyle(.secondary)
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        }
    }

    private func copy() {
        NSPasteboard.general.clearContents()
        NSPasteboard.general.setString(model.response, forType: .string)
    }
}

private func estimatedUSD(_ value: Double?) -> String {
    value?.formatted(.currency(code: "USD").precision(.fractionLength(6))) ?? "unavailable"
}

private struct TimingView: View {
    let metrics: BackendEvent.Metrics

    var body: some View {
        VStack(alignment: .leading, spacing: 6) {
            HStack(spacing: 15) {
                timing("First visible content", metrics.firstVisibleMs)
                timing("Generation", metrics.generationMs)
                timing("End to end", metrics.endToEndMs)
                if let technical = metrics.technicalRetrievalMs {
                    timing("Retrieval", technical)
                }
                Spacer()
            }
            if let cloud = metrics.cloud {
                Text("Tokens · input \(count(cloud.inputTokens)) · output \(count(cloud.outputTokens)) · reasoning \(count(cloud.reasoningTokens))")
                Text("Generation estimate \(estimatedUSD(cloud.estimatedCostUsd))")
            }
        }
        .padding(8)
        .background(.quaternary.opacity(0.35), in: .rect(cornerRadius: 8))
    }

    private func count(_ value: Int?) -> String { value?.formatted() ?? "unavailable" }

    private func timing(_ label: String, _ duration: Double?) -> some View {
        VStack(alignment: .leading, spacing: 2) {
            Text(label).font(.caption).foregroundStyle(.secondary)
            if let duration {
                Text("\(duration, format: .number.precision(.fractionLength(0))) ms").monospacedDigit()
            } else {
                Text("Unavailable")
            }
        }
        .accessibilityElement(children: .combine)
    }
}
