import AppKit
import InterviewCopilotCore
import SwiftUI

struct PracticeView: View {
    @Bindable var model: SessionViewModel
    @State private var showAudioHelp = false
    @State private var showHistory = false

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
        .toolbar {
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
                TranscriptView(segments: model.transcript, textSize: model.textSize)
                    .frame(minWidth: 200, idealWidth: 265)
                AnswerView(model: model)
                    .frame(minWidth: 270)
            }
            if let metrics = model.metrics {
                TimingView(metrics: metrics)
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

private struct TranscriptView: View {
    let segments: [SessionViewModel.Segment]
    let textSize: Double

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            Label("Transcript", systemImage: "waveform")
                .font(.headline)
                .accessibilityAddTraits(.isHeader)
            if segments.isEmpty {
                ContentUnavailableView("Waiting for audio", systemImage: "waveform",
                                       description: Text("Play a question in English through system audio."))
            } else {
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 10) {
                        ForEach(segments) { segment in
                            if !segment.text.isEmpty {
                                VStack(alignment: .leading, spacing: 4) {
                                    HStack {
                                        Text(displayTime(segment.timestampMs))
                                            .monospacedDigit()
                                        if !segment.final { Text("Partial") }
                                    }
                                    .font(.caption2)
                                    .foregroundStyle(.secondary)
                                    Text(segment.text)
                                        .font(.system(size: textSize))
                                        .foregroundStyle(segment.final ? .primary : .secondary)
                                }
                                .accessibilityElement(children: .combine)
                                .frame(maxWidth: .infinity, alignment: .leading)
                            }
                        }
                    }
                    .textSelection(.enabled)
                }
                .defaultScrollAnchor(.bottom, for: .sizeChanges)
                .defaultScrollAnchor(.top, for: .alignment)
            }
        }
        .padding(12)
        .frame(maxWidth: .infinity, maxHeight: .infinity, alignment: .topLeading)
    }

    private func displayTime(_ milliseconds: Int) -> String {
        let seconds = max(milliseconds, 0) / 1000
        return String(format: "%02d:%02d", seconds / 60, seconds % 60)
    }
}

private struct AnswerView: View {
    let model: SessionViewModel

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack {
                Label("Suggestion", systemImage: "text.bubble")
                    .font(.headline)
                    .accessibilityAddTraits(.isHeader)
                Spacer()
                Button("Request", systemImage: "sparkle", action: model.requestAnswer)
                    .disabled(!model.canRequest)
                    .keyboardShortcut(.return, modifiers: [.command])
                Button("Cancel", systemImage: "stop.circle", action: model.cancelAnswer)
                    .labelStyle(.iconOnly)
                    .disabled(!model.canCancel)
                    .help("Cancel generation")
                Button("Copy", systemImage: "doc.on.doc", action: copy)
                    .labelStyle(.iconOnly)
                    .disabled(model.response.isEmpty)
                    .help("Copy suggestion")
            }
            if model.cancellationPending {
                ProgressView("Cancelling…").controlSize(.small)
            } else if model.responseCancelled {
                Text("Generation cancelled").font(.caption).foregroundStyle(.secondary)
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 12) {
                    if let question = model.answerQuestion ?? model.latestQuestion {
                        GroupBox {
                            VStack(alignment: .leading, spacing: 10) {
                                questionLine("Original", question.original)
                                if let normalized = question.normalized {
                                    questionLine("Interpreted", normalized)
                                }
                            }
                            .frame(maxWidth: .infinity, alignment: .leading)
                        } label: {
                            Label(model.state == .generating ? "Processing question" :
                                    (model.answerQuestion == nil ? "Detected question" : "Question"),
                                  systemImage: "questionmark.bubble")
                        }
                    }
                    if let deferred = model.deferredQuestion {
                        questionLine("Pending question", deferred.original)
                    }
                    if model.pendingQuestionReplaced {
                        Text("A new question replaced the previous pending question.")
                            .font(.caption)
                            .foregroundStyle(.secondary)
                            .accessibilityAddTraits(.updatesFrequently)
                    }
                    if model.response.isEmpty {
                        Text(model.state == .generating ? "Waiting for the first token…" : "Request a suggestion when a question is available.")
                            .foregroundStyle(.secondary)
                    } else {
                        Text(model.response)
                            .font(.system(size: model.textSize))
                            .lineSpacing(6)
                            .frame(maxWidth: .infinity, alignment: .leading)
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

private struct TimingView: View {
    let metrics: BackendEvent.Metrics

    var body: some View {
        HStack(spacing: 15) {
            timing("First token", metrics.firstVisibleMs)
            timing("Generation", metrics.generationMs)
            timing("End to end", metrics.endToEndMs)
            if let technical = metrics.technicalRetrievalMs {
                timing("Retrieval", technical)
            }
            Spacer()
        }
        .padding(8)
        .background(.quaternary.opacity(0.35), in: .rect(cornerRadius: 8))
    }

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
