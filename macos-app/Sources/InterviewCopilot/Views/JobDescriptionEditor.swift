import InterviewCopilotCore
import SwiftUI
import UniformTypeIdentifiers

struct JobDescriptionEditor: View {
    let model: SessionViewModel
    let store: JobDescriptionStore

    @Environment(\.dismiss) private var dismiss
    @State private var job = JobDescription()
    @State private var initial = JobDescription()
    @State private var baseline: JobDescription?
    @State private var busy = true
    @State private var loaded = false
    @State private var showImport = false
    @State private var confirmRemove = false
    @State private var confirmDiscard = false
    @State private var failure: String?

    private var selected: URL? { model.configuration.jobDescription }
    private var hasDescription: Bool { selected != nil || baseline != nil }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Job Description").font(.title2).accessibilityAddTraits(.isHeader)
            if let selected {
                Text(selected == store.file ? "Using saved job description" : "Using selected text file")
                    .foregroundStyle(.secondary)
            } else if baseline != nil {
                Text("Saved locally · not selected for practice").foregroundStyle(.secondary)
            }
            if model.configuration.candidate == nil {
                Text("Select a candidate profile to use the description for ranking professional records.")
                    .font(.caption).foregroundStyle(.secondary)
            } else {
                Text("The description helps rank relevant professional records in the next session.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            TextField("Job title (optional)", text: $job.title)
                .accessibilityIdentifier("job-description-title")
                .disabled(busy)
            TextField("Company (optional)", text: $job.company)
                .disabled(busy)
            TextEditor(text: $job.description)
                .accessibilityLabel("Job description text")
                .accessibilityIdentifier("job-description-text")
                .frame(minHeight: 230)
                .border(.secondary.opacity(0.35))
                .disabled(busy)
            if let failure {
                Label(failure, systemImage: "exclamationmark.circle").font(.callout)
            }
            HStack {
                Button("Import Text…") { showImport = true }.disabled(busy)
                if hasDescription {
                    Button("Remove Description", role: .destructive) { confirmRemove = true }.disabled(busy)
                }
                Spacer()
                if busy { ProgressView().controlSize(.small).accessibilityLabel("Working on job description") }
                Button("Close") {
                    if job != initial { confirmDiscard = true }
                    else { dismiss() }
                }
                .disabled(busy)
                Button("Save and Use", action: save)
                    .buttonStyle(.borderedProminent)
                    .disabled(busy || !loaded || !job.isValid)
                    .accessibilityIdentifier("save-job-description")
            }
        }
        .padding(18)
        .frame(minWidth: 570, idealWidth: 640)
        .interactiveDismissDisabled()
        .task {
            do {
                baseline = try await store.load()
                loaded = true
                if let selected, selected != store.file {
                    job = try await JobDescriptionStore.readSelectedFile(selected)
                } else {
                    job = baseline ?? JobDescription()
                }
                initial = job
            } catch {
                showFailure(error)
            }
            busy = false
        }
        .fileImporter(isPresented: $showImport, allowedContentTypes: [.plainText, UTType(filenameExtension: "md") ?? .text]) { result in
            switch result {
            case .success(let url): run { job.description = try await JobDescriptionStore.readSelectedFile(url).description }
            case .failure(let error):
                if (error as NSError).code != NSUserCancelledError { showFailure(error) }
            }
        }
        .confirmationDialog("Remove job description?", isPresented: $confirmRemove, titleVisibility: .visible) {
            Button("Remove Description", role: .destructive, action: remove)
            Button("Cancel", role: .cancel) {}
        } message: {
            Text(selected != nil && selected != store.file
                 ? "The selected file will be disconnected from practice. The original file stays in place."
                 : "The locally saved description will be deleted from the editor.")
        }
        .confirmationDialog("Discard unsaved job changes?", isPresented: $confirmDiscard, titleVisibility: .visible) {
            Button("Discard Changes", role: .destructive) { dismiss() }
            Button("Keep Editing", role: .cancel) {}
        }
    }

    private func save() {
        run {
            try await store.save(job, replacing: baseline)
            model.configuration.jobDescription = store.file
            dismiss()
        }
    }

    private func remove() {
        run {
            if selected == nil || selected == store.file { try await store.remove(replacing: baseline) }
            model.configuration.jobDescription = nil
            dismiss()
        }
    }

    private func run(_ operation: @escaping () async throws -> Void) {
        guard !busy, !model.hasSession else { return }
        busy = true
        failure = nil
        Task {
            defer { busy = false }
            do { try await operation() }
            catch { showFailure(error) }
        }
    }

    private func showFailure(_ error: any Error) {
        failure = (error as? JobDescriptionStore.Failure)?.errorDescription
            ?? "Could not read or save the local job description. Check access and try again."
    }
}
