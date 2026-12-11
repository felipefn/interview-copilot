import AppKit
import InterviewCopilotCore
import SwiftUI
import UniformTypeIdentifiers

struct AnswerInspectorView: View {
    let model: SessionViewModel
    private enum Confirmation {
        case enable
        case export(AnswerInspection)

        var title: String {
            switch self {
            case .enable: "Collect private generation details?"
            case .export: "Export private generation details?"
            }
        }
    }

    @State private var pendingConfirmation: Confirmation?
    @State private var showsConfirmation = false
    @State private var exportFailed = false

    var body: some View {
        DisclosureGroup("Answer Inspector") {
            VStack(alignment: .leading, spacing: 10) {
                Toggle("Collect detailed diagnostics", isOn: Binding(
                    get: { model.configuration.inspectAnswers },
                    set: { enabled in
                        if enabled { confirm(.enable) }
                        else { model.configuration.inspectAnswers = false }
                    }
                ))
                .disabled(model.hasSession || model.configuration.demo)
                .help("Configure before starting a local backend session")
                if let report = model.answerInspection {
                    HStack {
                        Text(report.status.capitalized).foregroundStyle(.secondary)
                        Spacer()
                        Button("Export JSON…", systemImage: "square.and.arrow.up") {
                            confirm(.export(report))
                        }
                    }
                    ForEach(report.sections) { section in
                        DisclosureGroup(section.id) {
                            if section.id == "Retrieval and scores" {
                                Text("Scores describe how candidates ranked.")
                                    .foregroundStyle(.secondary)
                            }
                            Text(verbatim: section.text)
                                .font(.system(.caption, design: .monospaced))
                                .textSelection(.enabled)
                                .frame(maxWidth: .infinity, alignment: .leading)
                        }
                    }
                } else if model.inspectionUnavailable {
                    Text("This generation's diagnostic could not be displayed.")
                        .foregroundStyle(.secondary)
                } else if model.configuration.inspectAnswers {
                    Text("Details appear when a generation ends. Starting another generation replaces them.")
                        .foregroundStyle(.secondary)
                } else {
                    Text("Enable before starting a session. Detailed data stays in memory unless you export it.")
                        .foregroundStyle(.secondary)
                }
                if exportFailed {
                    Label("Could not export the diagnostic to that location.", systemImage: "exclamationmark.triangle")
                }
            }
            .font(.callout)
            .padding(.top, 6)
        }
        .alert(pendingConfirmation?.title ?? "Answer Inspector", isPresented: $showsConfirmation,
               presenting: pendingConfirmation) { confirmation in
            switch confirmation {
            case .enable:
                Button("Enable for local practice") {
                    pendingConfirmation = nil
                    if !model.hasSession { model.configuration.inspectAnswers = true }
                }
            case .export(let report):
                Button("Choose Location…") {
                    pendingConfirmation = nil
                    export(report)
                }
            }
            Button("Cancel", role: .cancel) { pendingConfirmation = nil }
        } message: { confirmation in
            switch confirmation {
            case .enable:
                Text("The Inspector can show questions, conversation excerpts, professional evidence, prompts and answers. It starts disabled each time the app opens.")
            case .export:
                Text("The JSON may contain private questions, context, prompts and answers. Choose a private destination.")
            }
        }
    }

    private func confirm(_ confirmation: Confirmation) {
        pendingConfirmation = confirmation
        showsConfirmation = true
    }

    private func export(_ report: AnswerInspection) {
        exportFailed = false
        let panel = NSSavePanel()
        panel.nameFieldStringValue = "generation.interview-inspection.json"
        panel.allowedContentTypes = [.json]
        panel.begin { result in
            guard result == .OK, let url = panel.url else { return }
            Task {
                do {
                    try await Task.detached { try report.write(to: url) }.value
                } catch {
                    exportFailed = true
                }
            }
        }
    }
}
