import InterviewCopilotCore
import SwiftUI
import UniformTypeIdentifiers

struct ProfessionalProfileEditor: View {
    let model: SessionViewModel
    let store: ProfessionalProfileStore

    @Environment(\.dismiss) private var dismiss
    @State private var profile = ProfessionalProfile()
    @State private var baseline: ProfessionalProfile?
    @State private var selectedID: String?
    @State private var draft: ProfileRecord?
    @State private var busy = true
    @State private var loaded = false
    @State private var message: String?
    @State private var showPDFPicker = false
    @State private var showTextPicker = false
    @State private var showPaste = false
    @State private var pasted = ""
    @State private var document: CVDocument?
    @State private var deleteID: String?
    @State private var confirmDiscard = false
    @State private var checked: Set<String> = []

    private var selected: ProfileRecord? { profile.records.first { $0.id == selectedID } }
    private var externalCandidate: URL? { model.configuration.candidate.flatMap { $0 == store.file ? nil : $0 } }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            HStack {
                Text("My Professional Profile").font(.title2).accessibilityAddTraits(.isHeader)
                Spacer()
                if busy { ProgressView().controlSize(.small).accessibilityLabel("Working on profile") }
                Button("Close", action: close).disabled(busy)
            }
            Text("Review and confirm suggestions before using them in practice. The profile stores records and source excerpts on this Mac. Full text is available for preview until you close the editor. The original PDF is left in place.")
                .font(.callout).foregroundStyle(.secondary)
            HStack {
                Button("Import CV") { showPDFPicker = true }
                    .accessibilityIdentifier("import-professional-cv")
                    // One fileImporter per view: SwiftUI ignores all but the last one chained on the same view.
                    .fileImporter(isPresented: $showPDFPicker, allowedContentTypes: [.pdf]) { importFile($0, pdf: true) }
                Button("Import Text") { showTextPicker = true }
                    .fileImporter(isPresented: $showTextPicker, allowedContentTypes: [.plainText]) { importFile($0, pdf: false) }
                Button("Paste Text") { showPaste = true }
                if externalCandidate != nil {
                    Button("Copy Selected Candidate TOML", action: copyLegacy)
                }
                Spacer()
                Button("Add Record", systemImage: "plus") { draft = ProfileRecord() }
            }
            .disabled(!loaded || busy || draft != nil)
            if let message {
                Label(message, systemImage: "exclamationmark.circle").font(.callout)
            }
            if let document {
                DisclosureGroup("Extracted text preview") {
                    ScrollView {
                        VStack(alignment: .leading, spacing: 8) {
                            ForEach(document.pages.indices, id: \.self) { page in
                                if document.source == .pdf { Text("Page \(page + 1)").font(.headline) }
                                Text(verbatim: document.pages[page]).textSelection(.enabled)
                                    .frame(maxWidth: .infinity, alignment: .leading)
                            }
                        }
                    }
                    .frame(maxHeight: 140)
                }
            }
            HSplitView {
                List(selection: $selectedID) {
                    let kinds: [ProfileRecord.Kind?] = ProfileRecord.Kind.allCases.map { Optional($0) } + [nil]
                    ForEach(kinds, id: \.self) { kind in
                        let records = profile.records.filter { $0.kind == kind }
                        if !records.isEmpty {
                            Section(kind?.title ?? "Needs a category") {
                                ForEach(records) { record in
                                    HStack(alignment: .firstTextBaseline) {
                                        Toggle(isOn: Binding(
                                            get: { checked.contains(record.id) },
                                            set: { on in if on { checked.insert(record.id) } else { checked.remove(record.id) } }
                                        )) { EmptyView() }
                                        .toggleStyle(.checkbox)
                                        .labelsHidden()
                                        .accessibilityLabel("Select \(record.title.isEmpty ? "untitled record" : record.title)")
                                        VStack(alignment: .leading) {
                                            Text(verbatim: record.title.isEmpty ? "Untitled record" : record.title).lineLimit(1)
                                            Text(record.status.rawValue.capitalized).font(.caption).foregroundStyle(.secondary)
                                        }
                                    }
                                    .tag(record.id)
                                }
                            }
                        }
                    }
                }
                .overlay {
                    if profile.records.isEmpty {
                        ContentUnavailableView("No records", systemImage: "person.crop.rectangle")
                    }
                }
                .frame(minWidth: 225)
                .disabled(draft != nil)
                if let draft {
                    ProfileRecordEditView(record: draft, apply: update, cancel: { self.draft = nil })
                        .id(draft.id).frame(minWidth: 350)
                } else if let selected {
                    detail(selected).frame(minWidth: 350)
                } else {
                    ContentUnavailableView("Select a record", systemImage: "list.bullet").frame(minWidth: 350)
                }
            }
            .disabled(busy)
            HStack {
                Text(externalCandidate == nil
                     ? "\(profile.records.filter { $0.status == .pending }.count) pending"
                     : "Saving and using this profile switches practice from the selected TOML to this editor profile.")
                    .font(.caption).foregroundStyle(.secondary)
                Spacer()
                let ready = Set(profile.readyToConfirm)
                let confirmable = ready.intersection(checked).count
                Button("Select All Ready") { checked = ready }
                    .disabled(busy || !loaded || draft != nil || ready.isEmpty)
                    .help("Check every pending record that is complete. Later duplicates are left unchecked.")
                Button("Reject Selected (\(checked.count))", role: .destructive) { remove(checked) }
                    .disabled(busy || !loaded || draft != nil || checked.isEmpty)
                    .help("Rejected records are deleted when you save the profile.")
                Button("Confirm Selected (\(confirmable))") {
                    profile.confirm(checked)
                    checked.subtract(ready)
                }
                .disabled(busy || !loaded || draft != nil || confirmable == 0)
                .help("Confirm the checked records that are complete. Incomplete records stay pending.")
                Button("Save and Use Profile", action: save)
                    .buttonStyle(.borderedProminent)
                    .disabled(busy || !loaded || draft != nil)
                    .accessibilityIdentifier("save-professional-profile")
            }
        }
        .padding(18)
        .frame(minWidth: 770, idealWidth: 860, minHeight: 530, idealHeight: 660)
        .interactiveDismissDisabled()
        .task {
            do {
                baseline = try await store.load()
                profile = baseline ?? ProfessionalProfile()
                loaded = true
            } catch {
                showFailure(error)
            }
            busy = false
        }
        .sheet(isPresented: $showPaste) {
            VStack(alignment: .leading, spacing: 12) {
                Text("Paste résumé text").font(.headline)
                TextEditor(text: $pasted).accessibilityLabel("Résumé text")
                HStack {
                    Button("Cancel") { showPaste = false; pasted = "" }
                    Spacer()
                    Button("Review Suggestions") {
                        let text = pasted
                        pasted = ""
                        showPaste = false
                        importDocument { try CVDocument(text: text) }
                    }
                    .disabled(pasted.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty)
                }
            }
            .padding().frame(width: 520, height: 330)
        }
        .confirmationDialog("Discard unsaved profile changes?", isPresented: $confirmDiscard, titleVisibility: .visible) {
            Button("Discard Changes", role: .destructive) { dismiss() }
            Button("Keep Editing", role: .cancel) {}
        }
    }

    private func detail(_ record: ProfileRecord) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text(record.status.rawValue.capitalized).font(.headline)
                Spacer()
                if record.fictional { Text("Fictional").font(.caption) }
                Button("Edit") { deleteID = nil; draft = record }.accessibilityIdentifier("edit-professional-record")
                Button("Delete", role: .destructive) { deleteID = record.id }
                    .accessibilityIdentifier("delete-professional-record")
            }
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    Text(verbatim: record.title).font(.title3)
                    Text(verbatim: record.details)
                    if !record.organization.isEmpty { LabeledContent("Organization", value: record.organization) }
                    if !record.role.isEmpty { LabeledContent("Role", value: record.role) }
                    if !record.period.isEmpty { LabeledContent("Period", value: record.period) }
                    if !record.skills.isEmpty { LabeledContent("Technologies", value: record.skills.joined(separator: ", ")) }
                    ForEach(record.results.indices, id: \.self) { index in
                        LabeledContent("Recorded result", value: record.results[index])
                    }
                    GroupBox("Source") {
                        VStack(alignment: .leading) {
                            Text(record.page.map { "\(record.source.title) · Page \($0)" } ?? record.source.title)
                                .font(.caption)
                            if !record.excerpt.isEmpty { Text(verbatim: record.excerpt) }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                    }
                }
                .frame(maxWidth: .infinity, alignment: .leading)
                .textSelection(.enabled)
            }
            if let duplicate = profile.duplicate(of: record) {
                Text("Possible duplicate · \(duplicate.status.rawValue.capitalized). Review both records before saving.")
                    .font(.caption)
            }
            if record.status != .confirmed && !record.canConfirm {
                Text("Choose a category and provide a title, details, and at least one profile before confirming.")
                    .font(.caption).foregroundStyle(.secondary)
            }
            if deleteID == record.id {
                Text("Delete this record? Save the profile to apply the deletion.")
                    .font(.caption)
                HStack {
                    Button("Cancel") { deleteID = nil }
                    Button("Delete Record", role: .destructive, action: deleteSelected)
                        .accessibilityIdentifier("confirm-delete-professional-record")
                }
            }
            HStack {
                Button("Reject", role: .destructive) { remove([record.id]) }
                    .help("Rejected records are deleted when you save the profile.")
                Button("Confirm Record") { changeStatus(.confirmed) }
                    .disabled(record.status == .confirmed || !record.canConfirm)
                    .accessibilityIdentifier("confirm-professional-record")
            }
        }
        .padding(12)
    }

    private func importFile(_ result: Result<URL, any Error>, pdf: Bool) {
        switch result {
        case .success(let url): importDocument { try await CVImport.read(url, pdf: pdf) }
        case .failure: message = "Could not open the selected file. Try selecting it again."
        }
    }

    private func importDocument(_ read: @escaping () async throws -> CVDocument) {
        run {
            let imported = try await read()
            let suggested = profile.newImports(await CVImport.suggestions(from: imported))
            document = imported
            profile.records.append(contentsOf: suggested)
            selectedID = suggested.first?.id ?? selectedID
            if suggested.isEmpty { message = "No new records: every part of this CV is already in the profile or was rejected." }
        }
    }

    private func copyLegacy() {
        guard let externalCandidate else { return }
        let configuration = model.configuration
        run {
            let copy = try await ProfessionalProfileStore.copyLegacy(externalCandidate, configuration: configuration)
            if profile.records.isEmpty && profile.candidate.displayName.isEmpty { profile.candidate = copy.candidate }
            var known = Set(profile.records.map(\.id))
            for var record in copy.records {
                if !known.insert(record.id).inserted {
                    if profile.records.contains(record) { continue }
                    record = record.copyForReview()
                    known.insert(record.id)
                }
                profile.records.append(record)
            }
            selectedID = profile.records.last?.id
        }
    }

    private func update(_ record: ProfileRecord) {
        if profile.records.contains(where: { $0.id == record.id }) { profile.update(record) }
        else { profile.records.append(record) }
        selectedID = record.id
        draft = nil
    }

    private func changeStatus(_ status: ProfileRecord.Status) {
        guard let selectedID, let index = profile.records.firstIndex(where: { $0.id == selectedID }) else { return }
        guard status != .confirmed || profile.records[index].canConfirm else { return }
        profile.records[index].status = status
    }

    private func remove(_ ids: Set<String>) {
        profile.reject(ids)
        checked.subtract(ids)
        if let selectedID, ids.contains(selectedID) { self.selectedID = profile.records.first?.id }
        if let deleteID, ids.contains(deleteID) { self.deleteID = nil }
    }

    private func deleteSelected() {
        guard let deleteID, deleteID == selectedID else { return }
        profile.reject([deleteID])
        selectedID = profile.records.first?.id
        self.deleteID = nil
    }

    private func save() {
        run {
            try await store.save(profile, replacing: baseline)
            baseline = profile
            model.configuration.candidate = store.file
            dismiss()
        }
    }

    private func close() {
        if draft != nil || profile != (baseline ?? ProfessionalProfile()) { confirmDiscard = true }
        else { dismiss() }
    }

    private func run(_ operation: @escaping () async throws -> Void) {
        guard loaded, !busy, !model.hasSession else { return }
        busy = true
        message = nil
        Task {
            defer { busy = false }
            do { try await operation() }
            catch { showFailure(error) }
        }
    }

    private func showFailure(_ error: any Error) {
        switch error {
        case let known as CVImport.Failure: message = known.errorDescription
        case let known as ProfessionalProfileStore.Failure: message = known.errorDescription
        case let known as BackendLaunchError: message = known.errorDescription
        default: message = "Could not complete the profile operation. Check access and try again."
        }
    }
}

private struct ProfileRecordEditView: View {
    @State var record: ProfileRecord
    let apply: (ProfileRecord) -> Void
    let cancel: () -> Void

    var body: some View {
        VStack {
            Form {
                Picker("Category", selection: $record.kind) {
                    Text("Choose a category").tag(nil as ProfileRecord.Kind?)
                    ForEach(ProfileRecord.Kind.allCases) { kind in Text(kind.title).tag(Optional(kind)) }
                }
                if record.kind == .personalAnswer {
                    TextField("Topic", text: $record.title).accessibilityIdentifier("professional-record-title")
                    TextField("Your answer", text: $record.details, axis: .vertical)
                    Text("Use words an interviewer would say in the topic, such as \"Salary expectation\", \"Availability to start\", \"Relocation and remote work\" or \"Why I'm looking for a new role\". Contact details are not needed.")
                        .font(.caption).foregroundStyle(.secondary)
                } else {
                    TextField("Title", text: $record.title).accessibilityIdentifier("professional-record-title")
                    TextField("Details", text: $record.details, axis: .vertical)
                    TextField("Organization", text: $record.organization)
                    TextField("Role", text: $record.role)
                    TextField("Period", text: $record.period)
                    TextField("Technologies or skills, comma separated", text: lines($record.skills, separator: ","))
                    TextField("Results, one per line", text: lines($record.results, separator: "\n"), axis: .vertical)
                }
                Section("Practice profiles") {
                    ForEach(SessionConfiguration.Profile.allCases) { profile in
                        Toggle(profile.title, isOn: Binding(get: { record.profiles.contains(profile.rawValue) }, set: { enabled in
                            if enabled { record.profiles.append(profile.rawValue) }
                            else { record.profiles.removeAll { $0 == profile.rawValue } }
                        }))
                    }
                }
                if record.status == .confirmed {
                    Text("Changes to a confirmed record return it to pending review.")
                        .font(.caption).foregroundStyle(.secondary)
                }
            }
            .formStyle(.grouped)
            HStack {
                Button("Cancel", action: cancel)
                Spacer()
                Button("Apply Changes") { apply(record) }
                    .accessibilityIdentifier("apply-professional-record")
            }
            .padding(12)
        }
    }

    private func lines(_ binding: Binding<[String]>, separator: String) -> Binding<String> {
        Binding(get: { binding.wrappedValue.joined(separator: separator) }, set: { text in
            binding.wrappedValue = text.components(separatedBy: separator)
        })
    }
}
