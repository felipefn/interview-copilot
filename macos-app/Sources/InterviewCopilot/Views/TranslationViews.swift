import AppKit
import InterviewCopilotCore
import SwiftUI
@preconcurrency import Translation

struct TranslationLanguageSettings: View {
    @Bindable var model: SessionViewModel
    @State private var authorizeDownload = false
    @State private var preparation: TranslationSession.Configuration?
    @State private var preparationFailed = false

    var body: some View {
        Section("Translation") {
            Toggle("Translation Enabled", isOn: $model.configuration.translation.enabled)
            if model.configuration.translation.enabled {
                LabeledContent("Target Language", value: model.configuration.translation.target.title)
                Toggle("Translate Questions", isOn: $model.configuration.translation.translateQuestions)
                Toggle("Translate Answers", isOn: $model.configuration.translation.translateAnswers)
                Toggle("Translate Conversation", isOn: $model.configuration.translation.translateConversation)
                    .help("Translate everything the interviewer says, not only questions. Runs on this Mac.")
                if preparation != nil {
                    ProgressView("Preparing language resources…").controlSize(.small)
                } else {
                    switch model.translationAvailability {
                    case .unchecked:
                        Text("Checking language resources…").font(.caption).foregroundStyle(.secondary)
                    case .installed:
                        Text("Language resources installed").font(.caption).foregroundStyle(.secondary)
                    case .needsDownload:
                        Button("Install Language Resources…") { authorizeDownload = true }
                            .accessibilityIdentifier("install-translation-language")
                    case .unsupported:
                        Text("Brazilian Portuguese translation is unavailable on this device.")
                            .font(.caption).foregroundStyle(.secondary)
                    }
                }
                if preparationFailed {
                    Text("The language resources are unavailable. Check your connection and try again.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
        }
        .task(id: model.configuration.translation.enabled) {
            if model.configuration.translation.enabled { await model.refreshTranslationResources() }
            else { preparation = nil }
        }
        .confirmationDialog("Install translation resources?", isPresented: $authorizeDownload, titleVisibility: .visible) {
            Button("Continue to macOS Download") { prepareLanguages() }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("macOS may download English and Portuguese (Brazil) language resources. Translation runs on this Mac after installation.")
        }
        .translationTask(preparation) { session in
            guard !model.hasSession else {
                preparation = nil
                return
            }
            do {
                try await session.prepareTranslation()
                // prepareTranslation can return while the system is still downloading.
                for _ in 0..<10 {
                    try Task.checkCancellation()
                    await model.refreshTranslationResources()
                    if model.translationAvailability != .needsDownload { break }
                    try await Task.sleep(for: .seconds(3))
                }
            } catch {
                if !Task.isCancelled { preparationFailed = true }
            }
            preparation = nil
        }
    }

    private func prepareLanguages() {
        guard !model.hasSession, model.configuration.translation.enabled,
              model.translationAvailability == .needsDownload else { return }
        preparationFailed = false
        preparation = AppleLocalTranslationService.preparationConfiguration(for: model.configuration.translation.target)
    }
}

struct LiveTranslationPanel: View {
    let model: SessionViewModel
    let part: TranslationPart

    var body: some View {
        let state = model.translationState(for: part)
        VStack(alignment: .leading, spacing: 5) {
            switch state {
            case .idle:
                Button("Translate", systemImage: "translate") { model.requestTranslation(of: part) }
                    .controlSize(.small)
            case .queued, .translating:
                Label(state == .queued ? "Translation queued" : "Translating…", systemImage: "translate")
                    .font(.caption).foregroundStyle(.secondary)
            case .failed(let issue):
                Text(issue.message).font(.caption).foregroundStyle(.secondary)
                Button("Retry Translation") { model.requestTranslation(of: part) }
                    .controlSize(.small)
            case .ready(let text, _):
                HStack {
                    Label(model.configuration.translation.target.title, systemImage: "translate")
                        .font(.caption).foregroundStyle(.secondary)
                    Spacer()
                    if let generation = model.selectedGeneration {
                        copyButton("Copy English", text: part == .question ? generation.questionUsed : generation.response)
                    }
                    copyButton("Copy Portuguese", text: text)
                }
                Group {
                    if part == .answer {
                        InterleavedTranslation(english: model.response, translation: text, size: model.textSize)
                    } else {
                        Text(verbatim: text).font(.system(size: model.textSize))
                    }
                }
                .textSelection(.enabled)
                .accessibilityIdentifier("live-translation-\(part.rawValue)")
            }
        }
        .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func copyButton(_ title: String, text: String) -> some View {
        Button(title) {
            NSPasteboard.general.clearContents()
            NSPasteboard.general.setString(text, forType: .string)
        }
        .controlSize(.small)
    }
}

/// English sentence first, its Portuguese line right below: quieter, smaller and tied to it by a thin rule,
/// so the eye can read either language straight through without losing the pairing.
private struct InterleavedTranslation: View {
    let english: String
    let translation: String
    let size: Double

    var body: some View {
        VStack(alignment: .leading, spacing: 18) {
            ForEach(Array(BilingualAlignment.paragraphs(english: english, translation: translation).enumerated()),
                    id: \.offset) { _, pairs in
                VStack(alignment: .leading, spacing: 10) {
                    ForEach(Array(pairs.enumerated()), id: \.offset) { _, pair in
                        VStack(alignment: .leading, spacing: 3) {
                            Text(verbatim: pair.english)
                                .font(.system(size: size))
                                .lineSpacing(3)
                            HStack(alignment: .top, spacing: 8) {
                                Capsule().fill(.tint.opacity(0.5)).frame(width: 2)
                                Text(verbatim: pair.translation)
                                    .font(.system(size: size * 0.88))
                                    .foregroundStyle(.secondary)
                                    .lineSpacing(2)
                            }
                            .fixedSize(horizontal: false, vertical: true)
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .accessibilityElement(children: .combine)
                    }
                }
            }
        }
    }
}
