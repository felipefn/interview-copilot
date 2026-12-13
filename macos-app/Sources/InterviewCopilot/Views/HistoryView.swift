import AppKit
import InterviewCopilotCore
import SwiftUI
import UniformTypeIdentifiers

struct HistoryView: View {
    let model: SessionViewModel
    let store: SessionHistoryStore
    @State private var sessions: [HistorySession] = []
    @State private var selected: String?
    @State private var detail: HistoryDetail?
    @State private var query = ""
    @State private var profile: String?
    @State private var modelId: String?
    @State private var limitDates = false
    @State private var from = Date.now
    @State private var through = Date.now
    @State private var refresh = 0
    @State private var issue: String?
    @State private var pendingDeletion: Deletion?
    @State private var confirmsDeletion = false
    @State private var editingFeedback: HistoryGeneration?
    @State private var showExport = false
    @State private var format = HistoryExport.Format.markdown
    @State private var anonymized = false

    private enum Deletion {
        case one(String), all
        var title: String {
            switch self {
            case .one: "Delete this session?"
            case .all: "Delete all saved sessions?"
            }
        }
    }

    private var filter: HistoryFilter {
        var value = HistoryFilter()
        value.question = query
        value.profile = profile
        value.model = modelId
        if limitDates {
            let calendar = Calendar.current
            value.from = calendar.startOfDay(for: from)
            value.until = calendar.date(byAdding: .day, value: 1, to: calendar.startOfDay(for: through))
        }
        return value
    }

    private struct ListRequest: Equatable {
        let filter: HistoryFilter
        let sessionRevision: Int
        let editRevision: Int
    }

    private struct DetailRequest: Equatable {
        let id: String?
        let revision: Int
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            HStack {
                Text("Session History").font(.title2.weight(.semibold)).accessibilityAddTraits(.isHeader)
                Spacer()
                Button("Delete All…", systemImage: "trash", role: .destructive) { confirmDeletion(.all) }
                    .accessibilityLabel("Delete all saved sessions")
                    .disabled(model.hasSession)
            }
            if !model.historyEnabled {
                Text("History is off for new sessions. You can enable it under Privacy.")
                    .font(.callout).foregroundStyle(.secondary)
            }
            if let issue {
                Label(issue, systemImage: "exclamationmark.triangle").font(.callout)
            }
            filters
            HSplitView {
                sessionList.frame(minWidth: 170, idealWidth: 205)
                sessionDetail.frame(minWidth: 240, maxWidth: .infinity, maxHeight: .infinity)
            }
        }
        .padding(14)
        .task(id: ListRequest(filter: filter, sessionRevision: model.historyRevision, editRevision: refresh)) {
            await loadSessions()
        }
        .task(id: DetailRequest(id: selected, revision: refresh)) { await loadDetail() }
        .alert(pendingDeletion?.title ?? "Delete history?", isPresented: $confirmsDeletion,
               presenting: pendingDeletion) { deletion in
            Button("Delete", role: .destructive) { Task { await delete(deletion) } }
            Button("Cancel", role: .cancel) {}
        } message: { _ in
            Text("This removes the selected history from the app. Exported files, backups and snapshots may still contain copies.")
        }
        .sheet(item: $editingFeedback) { generation in
            if let session = detail?.session {
                FeedbackEditor(existing: generation.feedback) { feedback in
                    try await store.saveFeedback(feedback, sessionId: session.id, generationId: generation.id)
                    refresh += 1
                }
            }
        }
    }

    private var filters: some View {
        VStack(alignment: .leading, spacing: 8) {
            TextField("Search questions", text: $query).textFieldStyle(.roundedBorder)
            HStack {
                Picker("Profile", selection: $profile) {
                    Text("All").tag(nil as String?)
                    ForEach(SessionConfiguration.Profile.allCases) { Text($0.title).tag(Optional($0.rawValue)) }
                }
                Picker("Model", selection: $modelId) {
                    Text("All").tag(nil as String?)
                    ForEach(SessionConfiguration.Model.allCases) { Text($0.title).tag(Optional($0.rawValue)) }
                }
                Toggle("Date range", isOn: $limitDates).fixedSize()
            }
            if limitDates {
                HStack {
                    DatePicker("From", selection: $from, displayedComponents: .date)
                    DatePicker("Through", selection: $through, in: Calendar.current.startOfDay(for: from)...,
                               displayedComponents: .date)
                }
                .onChange(of: from) { _, value in
                    if through < Calendar.current.startOfDay(for: value) { through = value }
                }
            }
        }
        .controlSize(.small)
    }

    @ViewBuilder private var sessionList: some View {
        if sessions.isEmpty {
            ContentUnavailableView("No saved sessions", systemImage: "clock",
                                   description: Text("Completed and interrupted sessions appear here when history is enabled."))
        } else {
            List(sessions, selection: $selected) { session in
                VStack(alignment: .leading, spacing: 4) {
                    Text(session.startedAt.formatted(date: .abbreviated, time: .shortened))
                    Text(profileTitle(session.profile) + " · " + modelTitle(session.selectedModel))
                        .font(.caption).foregroundStyle(.secondary)
                    if session.status != .completed {
                        Text(session.status.rawValue.capitalized).font(.caption).foregroundStyle(.secondary)
                    }
                }
                .padding(.vertical, 4)
                .tag(session.id)
            }
        }
    }

    @ViewBuilder private var sessionDetail: some View {
        if let detail, detail.session.id == selected {
            ScrollView {
                VStack(alignment: .leading, spacing: 14) {
                    overview(detail)
                    let answers = Dictionary(grouping: detail.generations, by: \.questionId)
                    ForEach(detail.questions) { question in
                        VStack(alignment: .leading, spacing: 8) {
                            Text(question.original).font(.headline).textSelection(.enabled)
                            if let kind = question.kind { Text(kind).font(.caption).foregroundStyle(.secondary) }
                            let generations = answers[question.id] ?? []
                            if generations.isEmpty { Text("No answer generated.").foregroundStyle(.secondary) }
                            ForEach(generations) { generation in
                                HistoryAnswerView(generation: generation) { editingFeedback = generation }
                            }
                        }
                        .frame(maxWidth: .infinity, alignment: .leading)
                        Divider()
                    }
                }
                .padding(12)
            }
        } else {
            ContentUnavailableView("Select a session", systemImage: "text.bubble")
        }
    }

    private func overview(_ detail: HistoryDetail) -> some View {
        VStack(alignment: .leading, spacing: 8) {
            Text(detail.session.model).font(.headline)
            if let endedAt = detail.session.endedAt {
                Text("\(detail.session.startedAt.formatted(date: .abbreviated, time: .shortened)) – \(endedAt.formatted(date: .abbreviated, time: .shortened))")
                    .font(.caption).foregroundStyle(.secondary)
            }
            Text("\(detail.session.answerStyle.title) · \(detail.session.strategy)")
                .font(.caption).foregroundStyle(.secondary)
            Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 4) {
                GridRow {
                    summary("Duration", (detail.session.duration ?? 0).formatted(.number.precision(.fractionLength(0))) + " s")
                    summary("Questions", detail.questions.count.formatted())
                }
                GridRow {
                    summary("Median end to end", detail.medianLatencyMs.map { milliseconds($0) } ?? "Unavailable")
                    summary("Cancelled", detail.cancelledCount.formatted())
                }
            }
            HStack {
                Button("Export…", systemImage: "square.and.arrow.up") { showExport = true }
                    .popover(isPresented: $showExport) {
                        VStack(alignment: .leading, spacing: 10) {
                            Picker("Format", selection: $format) {
                                ForEach(HistoryExport.Format.allCases) { Text($0.title).tag($0) }
                            }
                            Toggle("Anonymize identifying metadata", isOn: $anonymized)
                            Text("Questions, answers and notes can still contain sensitive information. Review the export before sharing.")
                                .font(.caption).foregroundStyle(.secondary)
                            Button("Choose Location…") {
                                showExport = false
                                export(detail)
                            }
                        }
                        .padding().frame(width: 290)
                    }
                Button("Delete…", systemImage: "trash", role: .destructive) {
                    confirmDeletion(.one(detail.session.id))
                }
                .accessibilityLabel("Delete the selected session")
                .disabled(model.hasSession)
            }
        }
    }

    private func summary(_ name: String, _ value: String) -> some View {
        LabeledContent(name) { Text(value).monospacedDigit() }.font(.caption)
    }

    private func loadSessions() async {
        let requested = filter
        do {
            if !requested.question.isEmpty { try await Task.sleep(for: .milliseconds(150)) }
            let result = try await store.sessions(matching: requested)
            guard !Task.isCancelled else { return }
            sessions = result
            if !result.contains(where: { $0.id == selected }) { selected = result.first?.id }
        } catch is CancellationError {} catch {
            if !Task.isCancelled { issue = error.localizedDescription }
        }
    }

    private func loadDetail() async {
        guard let id = selected else { detail = nil; return }
        do {
            let result = try await store.detail(id)
            if !Task.isCancelled, selected == id { detail = result }
        } catch {
            if !Task.isCancelled { issue = error.localizedDescription }
        }
    }

    private func confirmDeletion(_ deletion: Deletion) {
        pendingDeletion = deletion
        confirmsDeletion = true
    }

    private func delete(_ deletion: Deletion) async {
        guard !model.hasSession else { return }
        issue = nil
        do {
            switch deletion {
            case .one(let id):
                try await store.delete(id)
                if selected == id { selected = nil; detail = nil }
            case .all:
                try await store.deleteAll()
                selected = nil
                detail = nil
            }
            refresh += 1
        } catch {
            issue = error.localizedDescription
        }
    }

    private func export(_ detail: HistoryDetail) {
        let panel = NSSavePanel()
        let chosenFormat = format
        let isAnonymous = anonymized
        panel.directoryURL = URL.downloadsDirectory
        panel.nameFieldStringValue = "practice.interview-session." + chosenFormat.fileExtension
        panel.allowedContentTypes = [UTType(filenameExtension: chosenFormat.fileExtension) ?? .plainText]
        panel.begin { result in
            guard result == .OK, let url = panel.url else { return }
            Task {
                do {
                    try await Task.detached {
                        try HistoryExport.write(detail, format: chosenFormat, anonymized: isAnonymous, to: url)
                    }.value
                } catch {
                    issue = "The session could not be exported to that location."
                }
            }
        }
    }

    private func profileTitle(_ value: String) -> String {
        SessionConfiguration.Profile(rawValue: value)?.title ?? value
    }

    private func modelTitle(_ value: String) -> String {
        SessionConfiguration.Model(rawValue: value)?.title ?? value
    }
}

private struct HistoryAnswerView: View {
    let generation: HistoryGeneration
    let editFeedback: () -> Void

    var body: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 8) {
                if let provenance = generation.provenance {
                    LabeledContent(provenance.source == .corrected ? "Manual correction" : "Generation input",
                                   value: provenance.inputText).textSelection(.enabled)
                }
                if let interpreted = generation.interpreted {
                    LabeledContent("Question used", value: interpreted).textSelection(.enabled)
                }
                if !generation.intents.isEmpty {
                    LabeledContent("Intents", value: generation.intents.joined(separator: ", ")).font(.caption)
                }
                if generation.response.isEmpty {
                    Text("No response text.").foregroundStyle(.secondary)
                } else {
                    Text(generation.response).textSelection(.enabled)
                }
                if let retrieval = generation.retrieval { sources(retrieval) }
                if let timing = generation.metrics {
                    DisclosureGroup("Latency metrics") {
                        ForEach(timing.latencies, id: \.label) { item in
                            LabeledContent(item.label, value: milliseconds(item.milliseconds)).font(.caption)
                        }
                    }
                }
                if let feedback = generation.feedback {
                    Text("Accuracy \(feedback.technicalAccuracy) · Naturalness \(feedback.spokenNaturalness) · Relevance \(feedback.relevance) · Completeness \(feedback.completeness)")
                        .font(.caption).foregroundStyle(.secondary)
                    if let notes = feedback.notes { Text(notes).font(.callout).textSelection(.enabled) }
                }
                if !generation.response.isEmpty {
                    HStack {
                        Button("Copy", systemImage: "document.on.document") {
                            NSPasteboard.general.clearContents()
                            NSPasteboard.general.setString(generation.response, forType: .string)
                        }
                        Button(generation.feedback == nil ? "Rate Answer…" : "Edit Feedback…", action: editFeedback)
                    }
                }
            }
            .frame(maxWidth: .infinity, alignment: .leading)
        } label: {
            Text("\(generation.status.rawValue.capitalized) · \(generation.feedback == nil ? "Not rated" : "Rated")")
        }
    }

    private func sources(_ retrieval: HistoryRetrieval) -> some View {
        DisclosureGroup("Technical sources · \(retrieval.chunksUsed)/\(retrieval.chunksRetrieved) used") {
            VStack(alignment: .leading, spacing: 5) {
                Text(retrieval.fallback ? "\(retrieval.strategy) · fallback" : retrieval.strategy)
                ForEach(retrieval.sources ?? []) { source in
                    VStack(alignment: .leading, spacing: 2) {
                        Text(source.title)
                        Text([source.section, source.category, source.used ? "Used in prompt" : "Retrieved"]
                            .filter { !$0.isEmpty }.joined(separator: " · ")).foregroundStyle(.secondary)
                    }
                }
            }
            .font(.caption).frame(maxWidth: .infinity, alignment: .leading)
        }
    }
}

private struct FeedbackEditor: View {
    @Environment(\.dismiss) private var dismiss
    @State private var technical: Int
    @State private var naturalness: Int
    @State private var relevance: Int
    @State private var completeness: Int
    @State private var notes: String
    @State private var saving = false
    @State private var issue: String?
    let save: (HumanFeedback) async throws -> Void

    init(existing: HumanFeedback?, save: @escaping (HumanFeedback) async throws -> Void) {
        _technical = State(initialValue: existing?.technicalAccuracy ?? 0)
        _naturalness = State(initialValue: existing?.spokenNaturalness ?? 0)
        _relevance = State(initialValue: existing?.relevance ?? 0)
        _completeness = State(initialValue: existing?.completeness ?? 0)
        _notes = State(initialValue: existing?.notes ?? "")
        self.save = save
    }

    var body: some View {
        VStack(alignment: .leading, spacing: 12) {
            Text("Human Feedback").font(.headline)
            Form {
                rating("Technical accuracy", $technical)
                rating("Spoken naturalness", $naturalness)
                rating("Relevance", $relevance)
                rating("Completeness", $completeness)
                TextField("Notes (optional)", text: $notes, axis: .vertical).lineLimit(3...7)
            }
            if let issue { Text(issue).font(.caption) }
            HStack {
                Spacer()
                Button("Cancel") { dismiss() }.keyboardShortcut(.cancelAction).disabled(saving)
                Button("Save Feedback") {
                    saving = true
                    Task {
                        defer { saving = false }
                        do {
                            try await save(HumanFeedback(technicalAccuracy: technical, spokenNaturalness: naturalness,
                                                         relevance: relevance, completeness: completeness, notes: notes))
                            dismiss()
                        } catch { issue = error.localizedDescription }
                    }
                }
                .keyboardShortcut(.defaultAction)
                .disabled(saving || [technical, naturalness, relevance, completeness].contains(0))
            }
        }
        .padding(18).frame(width: 405)
    }

    private func rating(_ label: String, _ value: Binding<Int>) -> some View {
        Picker(label, selection: value) {
            Text("Select…").tag(0)
            ForEach(1...5, id: \.self) { Text($0.formatted()).tag($0) }
        }
    }
}

private func milliseconds(_ value: Double) -> String {
    value.formatted(.number.precision(.fractionLength(0))) + " ms"
}
