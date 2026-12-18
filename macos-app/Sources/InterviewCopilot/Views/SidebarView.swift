import AppKit
import InterviewCopilotCore
import SwiftUI
import UniformTypeIdentifiers

struct SidebarView: View {
    @Bindable var model: SessionViewModel
    @State private var confirmRestore = false
    @State private var confirmHistory = false
    @State private var confirmCloud = false
    @State private var cloudSharing = SessionConfiguration.CloudSharing()

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                Form {
                    Section("Practice setup") {
                        Picker("Knowledge profile", selection: $model.configuration.profile) {
                            ForEach(SessionConfiguration.Profile.allCases) { Text($0.title).tag($0) }
                        }
                        Picker("Interview type", selection: $model.configuration.interviewType) {
                            ForEach(SessionConfiguration.InterviewType.allCases) { Text($0.title).tag($0) }
                        }
                        .accessibilityIdentifier("interview-type-picker")
                        Picker("Generation provider", selection: $model.configuration.provider) {
                            ForEach(SessionConfiguration.Provider.allCases) { Text($0.title).tag($0) }
                        }
                        .disabled(model.configuration.demo)
                        if model.configuration.provider == .lmStudio || model.configuration.demo {
                            Picker("Model", selection: $model.configuration.model) {
                                ForEach(SessionConfiguration.Model.allCases) { Text($0.title).tag($0) }
                            }
                        } else if model.configuration.provider == .anthropic {
                            Picker("Model", selection: $model.configuration.anthropicModel) {
                                Text("Claude Haiku 5.5 — fastest").tag("claude-haiku-5-5")
                                Text("Claude Sonnet 5.5 — balanced").tag("claude-sonnet-5-5")
                                Text("Claude Opus 5.5 — slower").tag("claude-opus-5-5")
                            }
                        } else {
                            TextField("OpenAI model ID", text: $model.configuration.openAIModel)
                        }
                        Picker("Answer style", selection: $model.configuration.answerStyle) {
                            ForEach(SessionConfiguration.AnswerStyle.allCases) { Text($0.title).tag($0) }
                        }
                        Picker("English level", selection: $model.configuration.englishLevel) {
                            ForEach(SessionConfiguration.EnglishLevel.allCases) { Text($0.title).tag($0) }
                        }
                        Picker("Technical depth", selection: $model.configuration.technicalDepth) {
                            ForEach(SessionConfiguration.TechnicalDepth.allCases) { Text($0.title).tag($0) }
                        }
                        Toggle("Detect questions automatically", isOn: $model.configuration.autoQuestion)
                        TextField("Silence (ms)", value: $model.configuration.questionSilenceMS, format: .number)
                            .disabled(!model.configuration.autoQuestion)
                        if !model.hasValidSilenceInterval {
                            Text("Enter a silence interval greater than zero.").font(.caption).foregroundStyle(.secondary)
                        }
                        Toggle("Normalize technical terms", isOn: $model.configuration.normalizeTechnicalTerms)
                        Toggle("Use knowledge base (RAG)", isOn: $model.configuration.rag)
                        Toggle("Demo backend", isOn: $model.configuration.demo)
                    }

                    TranslationLanguageSettings(model: model)

                    Section("Audio source") {
                        Picker("Capture", selection: $model.configuration.audioSourceId) {
                            Text("System Audio").tag("system")
                            ForEach(model.audioSources) { source in
                                let active = source.processes?.contains { $0.isRunningOutput } == true
                                Text(active ? source.name + " · Playing" : source.name).tag(source.id)
                            }
                            if model.configuration.audioSourceId != "system",
                               !model.audioSources.contains(where: { $0.id == model.configuration.audioSourceId }) {
                                Text("Selected source unavailable").tag(model.configuration.audioSourceId)
                            }
                        }
                        Button("Refresh audio sources", systemImage: "arrow.clockwise") {
                            Task { await model.refreshAudioSources() }
                        }
                        .disabled(model.isRefreshingAudio)
                        if let error = model.audioDiscoveryError {
                            Text(error).font(.caption).foregroundStyle(.secondary)
                        } else if model.audioSources.isEmpty && !model.isRefreshingAudio {
                            Text("Play audio in an app to make it available.").font(.caption).foregroundStyle(.secondary)
                        }
                    }
                    .disabled(model.configuration.demo)

                    if model.configuration.provider.isCloud && !model.configuration.demo {
                        CloudSettings(model: model, provider: model.configuration.provider)
                            .id(model.configuration.provider)
                    }

                    Section("Backend") {
                        if model.configuration.provider == .lmStudio || model.configuration.rag {
                            TextField(model.configuration.provider.isCloud ? "Local embeddings URL" : "LM Studio URL",
                                      text: $model.configuration.endpoint)
                                .textFieldStyle(.roundedBorder)
                            if !model.hasValidEndpoint {
                                Text("Enter a local HTTP URL without credentials, such as http://127.0.0.1:1234/v1.")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                            Picker("LM Studio API", selection: $model.configuration.api) {
                                ForEach(SessionConfiguration.API.allCases) { Text($0.title).tag($0) }
                            }
                        }
                        FileChoice("Project folder", value: $model.configuration.project, directory: true)
                        FileChoice("Python or uv", value: $model.configuration.launcher)
                        Button("Check Backend", systemImage: "stethoscope") {
                            Task { await model.checkBackend() }
                        }
                        .disabled(model.isCheckingBackend)
                        if model.isCheckingBackend {
                            ProgressView("Checking backend…").controlSize(.small)
                        } else if let result = model.backendCheck {
                            ForEach(result.checks) { check in
                                Label {
                                    VStack(alignment: .leading, spacing: 2) {
                                        Text(check.id.rawValue).fontWeight(.medium)
                                        Text("\(check.requirement.rawValue) · \(check.message)")
                                            .foregroundStyle(.secondary)
                                    }
                                    .fixedSize(horizontal: false, vertical: true)
                                } icon: {
                                    Image(systemName: check.status.icon)
                                        .accessibilityLabel(check.status.rawValue)
                                }
                                .font(.caption)
                            }
                        }
                    }
                    .disabled(model.configuration.demo)

                    Section {
                        Button("Restore Defaults") { confirmRestore = true }
                            .disabled(model.isCheckingBackend)
                        if let issue = model.settingsIssue {
                            Label(issue, systemImage: "exclamationmark.circle").font(.caption)
                        }
                    }

                    Section("Professional context") {
                        FileChoice("Candidate profile", value: $model.configuration.candidate,
                                   types: [UTType(filenameExtension: "toml") ?? .plainText])
                    }
                    .disabled(model.configuration.demo)

                    if model.historyStore != nil {
                        Section("Privacy") {
                            Toggle("Save local session history", isOn: Binding(
                                get: { model.historyEnabled },
                                set: { enabled in
                                    if enabled { confirmHistory = true }
                                    else { model.setHistoryEnabled(false) }
                                }
                            ))
                            if model.historyPausedForProfessionalContext {
                                Text("Session history is paused while an editor profile is selected. Answers may quote its records.")
                                    .font(.caption).foregroundStyle(.secondary)
                            }
                            if let issue = model.historyIssue {
                                Label(issue, systemImage: "exclamationmark.circle").font(.caption)
                            }
                        }
                    }
                }
                .formStyle(.grouped)
                .disabled(model.hasSession)
            }
            Divider()
            Button {
                if model.canStart {
                    if model.configuration.provider.isCloud && !model.configuration.demo {
                        cloudSharing = SessionConfiguration.CloudSharing()
                        confirmCloud = true
                    } else {
                        model.start()
                    }
                } else {
                    model.stop()
                }
            } label: {
                Label(model.hasSession ? "Stop Practice Session" : "Start Practice Session",
                      systemImage: model.hasSession ? "stop.fill" : "play.fill")
                    .frame(maxWidth: .infinity)
            }
            .buttonStyle(.borderedProminent)
            .controlSize(.large)
            .disabled(model.state == .stopping)
            .padding(14)
            .help("For interview practice and authorized use")
        }
        .sheet(isPresented: $confirmCloud) {
            VStack(alignment: .leading, spacing: 14) {
                let service = model.configuration.provider.serviceName
                Text("Authorize \(service) for this session").font(.headline)
                Text("Start only for interview practice or when you have permission to use assistance. \(service) will process the selected data and API usage may incur charges.")
                Group {
                    Toggle("Interpreted question", isOn: $cloudSharing.question)
                    Toggle("Recent question and answer for follow-ups", isOn: $cloudSharing.recentContext)
                    Text("Turn this on to share the previous interpreted question and its English suggested answer, only when a question refers back to it. Translations and the rest of the conversation are never shared. Leaving it off may reduce follow-up answer quality.")
                        .font(.caption).foregroundStyle(.secondary)
                    Toggle("Retrieved technical evidence", isOn: $cloudSharing.technicalEvidence)
                        .disabled(!model.configuration.rag)
                    Toggle("Confirmed professional records", isOn: $cloudSharing.professionalRecords)
                        .disabled(model.configuration.candidate == nil)
                }
                Text("\(service) retention policies still apply.")
                    .font(.caption).foregroundStyle(.secondary)
                HStack {
                    Spacer()
                    Button("Cancel", role: .cancel) { confirmCloud = false }
                        .keyboardShortcut(.cancelAction)
                    Button("Authorize and Start") {
                        confirmCloud = false
                        model.start(cloudSharing: cloudSharing)
                    }
                    .buttonStyle(.borderedProminent)
                    .disabled(!cloudSharing.question)
                }
            }
            .padding(22)
            .frame(width: 420)
        }
        .confirmationDialog("Restore default preferences?", isPresented: $confirmRestore, titleVisibility: .visible) {
            Button("Restore Defaults", role: .destructive) { model.restoreDefaults() }
        } message: {
            Text("This restores your default preferences and turns off history for new sessions. Saved sessions are kept.")
        }
        .confirmationDialog("Save future practice sessions on this Mac?", isPresented: $confirmHistory,
                            titleVisibility: .visible) {
            Button("Allow Local History") { model.setHistoryEnabled(true) }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("Transcribed questions, generated answers, sources, timings and any feedback will be saved locally. Audio and other transcript segments stay out of history. You can turn this off or delete saved sessions at any time after practice.")
        }
        .task(id: model.configuration.project) {
            while !Task.isCancelled {
                await model.refreshAudioSources()
                try? await Task.sleep(for: .seconds(4))
            }
        }
        .navigationSplitViewColumnWidth(min: 238, ideal: 268, max: 330)
    }
}

private struct CloudSettings: View {
    @Bindable var model: SessionViewModel
    let provider: SessionConfiguration.Provider
    @State private var key = ""
    @State private var hasKey = false
    @State private var message: String?
    @State private var confirmRemoval = false
    private var credentials: OpenAICredentials { provider == .anthropic ? .anthropic : OpenAICredentials() }

    var body: some View {
        Section(provider.serviceName) {
            SecureField(hasKey ? "Replacement API key" : "API key", text: $key)
            HStack {
                Button(hasKey ? "Replace Key" : "Save Key") {
                    do {
                        try credentials.save(key)
                        key = ""
                        hasKey = true
                        message = "Key saved in macOS Keychain."
                        model.invalidateBackendCheck()
                    } catch {
                        message = error.localizedDescription
                    }
                }
                .disabled(key.isEmpty || model.isCheckingBackend)
                Button("Remove Key") { confirmRemoval = true }
                    .disabled(!hasKey || model.isCheckingBackend)
            }
            Button("Verify Key and Model") { Task { await model.checkBackend() } }
                .disabled(!hasKey || model.isCheckingBackend)
            if provider == .anthropic && !hasKey {
                Text("Without a saved key, the session uses `ant auth login` credentials from Terminal. Credits are bought under Billing in the Claude Console.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if let message {
                Text(message).font(.caption).foregroundStyle(.secondary)
            }
            TextField("Output token limit", value: $model.configuration.openAIMaxOutputTokens, format: .number)
            TextField("Calls per session", value: $model.configuration.openAIMaxCalls, format: .number)
        }
        .task {
            do {
                hasKey = try credentials.exists()
                message = hasKey ? "Key saved in macOS Keychain." : nil
            } catch {
                message = error.localizedDescription
            }
        }
        .confirmationDialog("Remove the saved \(provider.serviceName) key?", isPresented: $confirmRemoval,
                            titleVisibility: .visible) {
            Button("Remove Key", role: .destructive) {
                do {
                    try credentials.remove()
                    key = ""
                    hasKey = false
                    message = "Key removed from macOS Keychain."
                    model.invalidateBackendCheck()
                } catch {
                    message = error.localizedDescription
                }
            }
        }
    }
}

private struct FileChoice: View {
    let label: String
    @Binding var value: URL?
    var directory: Bool
    var types: [UTType]

    init(_ label: String, value: Binding<URL?>, directory: Bool = false, types: [UTType] = []) {
        self.label = label
        self._value = value
        self.directory = directory
        self.types = types
    }

    var body: some View {
        LabeledContent(label) {
            HStack(spacing: 5) {
                Button(value?.lastPathComponent ?? (directory || label == "Python or uv" ? "Auto" : "Choose…")) { choose() }
                    .lineLimit(1)
                    .help(value?.path ?? "Choose \(label.lowercased())")
                    .accessibilityLabel("Choose \(label.lowercased())")
                if value != nil {
                    Button { value = nil } label: { Image(systemName: "xmark.circle.fill") }
                        .buttonStyle(.plain)
                        .accessibilityLabel("Clear \(label.lowercased())")
                }
            }
        }
    }

    private func choose() {
        let open = NSOpenPanel()
        open.canChooseDirectories = directory
        open.canChooseFiles = !directory
        open.allowsMultipleSelection = false
        open.allowedContentTypes = types
        open.directoryURL = directory ? value : value?.deletingLastPathComponent()
        open.message = "Select \(label.lowercased())"
        open.begin { result in
            if result == .OK { value = open.url }
        }
    }
}
