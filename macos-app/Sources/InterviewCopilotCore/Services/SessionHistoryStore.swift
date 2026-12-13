import Foundation

enum HistoryWrite: Sendable {
    case start(HistorySession)
    case question(HistoryQuestion)
    case generation(HistoryGeneration, question: HistoryQuestion? = nil)
    case heartbeat
    case finish(HistorySession.Status, generation: HistoryGeneration?, question: HistoryQuestion?)
}

public actor SessionHistoryStore {
    private let file: URL
    private var database: HistoryDatabase?
    private let encoder = JSONEncoder()
    private let decoder = JSONDecoder()

    public init(directory: URL = URL.applicationSupportDirectory.appending(path: "local.interviewcopilot.practice/History")) {
        file = directory.appending(path: "sessions.sqlite3")
    }

    public func sessions(matching filter: HistoryFilter = .init()) throws -> [HistorySession] {
        guard let db = try open(create: false) else { return [] }
        let sessions = try db.fetch(Self.sessionSelect + """
            WHERE ended_at IS NOT NULL AND (? IS NULL OR profile = ?) AND (? IS NULL OR selected_model = ? OR model = ?)
              AND (? IS NULL OR started_at >= ?) AND (? IS NULL OR started_at < ?)
            ORDER BY started_at DESC, id
            """, [
                .optionalText(filter.profile), .optionalText(filter.profile),
                .optionalText(filter.model), .optionalText(filter.model), .optionalText(filter.model),
                filter.from.map(HistoryDatabase.Value.date) ?? .null, filter.from.map(HistoryDatabase.Value.date) ?? .null,
                filter.until.map(HistoryDatabase.Value.date) ?? .null, filter.until.map(HistoryDatabase.Value.date) ?? .null,
            ], Self.readSession)
        let query = filter.question.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !query.isEmpty else { return sessions }
        return try sessions.filter { session in
            try db.fetch("""
                SELECT original FROM questions WHERE session_id = ?
                UNION ALL SELECT interpreted FROM generations WHERE session_id = ? AND interpreted IS NOT NULL
                """, [.text(session.id), .text(session.id)]) { try $0.requiredText(0) }
                .contains { $0.localizedStandardContains(query) }
        }
    }

    public func detail(_ id: String) throws -> HistoryDetail? {
        guard let db = try open(create: false),
              let session = try db.fetch(Self.sessionSelect + "WHERE id = ? AND ended_at IS NOT NULL",
                                         [.text(id)], Self.readSession).first else { return nil }
        let questions = try db.fetch("SELECT id, original, kind FROM questions WHERE session_id = ? ORDER BY rowid",
                                     [.text(id)]) { row in
            HistoryQuestion(id: try row.requiredText(0), original: try row.requiredText(1), kind: row.text(2))
        }
        return HistoryDetail(session: session, questions: questions, generations: try generations(id, db))
    }

    public func saveFeedback(_ feedback: HumanFeedback, sessionId: String, generationId: String) throws {
        guard feedback.isValid else { throw HistoryError.invalidFeedback }
        guard let db = try open(create: false) else { throw HistoryError.notFound }
        try db.transaction {
            guard var generation = try db.fetch("""
                SELECT g.payload FROM generations g JOIN sessions s ON s.id = g.session_id
                WHERE g.session_id = ? AND g.id = ? AND s.ended_at IS NOT NULL
                """, [.text(sessionId), .text(generationId)], decodeGeneration).first,
                  !generation.response.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty,
                  generation.status != .streaming else { throw HistoryError.notFound }
            generation.feedback = feedback
            try saveGeneration(generation, sessionId, db)
        }
    }

    public func delete(_ id: String) throws {
        guard let db = try open(create: false) else { return }
        try db.transaction {
            guard try !db.fetch("SELECT id FROM sessions WHERE id = ? AND ended_at IS NULL", [.text(id)],
                                { try $0.requiredText(0) }).contains(id) else { throw HistoryError.activeSession }
            try db.run("DELETE FROM sessions WHERE id = ?", [.text(id)])
        }
    }

    public func deleteAll() throws {
        guard let db = try open(create: false) else { return }
        try db.transaction {
            guard try db.fetch("SELECT id FROM sessions WHERE ended_at IS NULL LIMIT 1", [],
                               { try $0.requiredText(0) }).isEmpty else { throw HistoryError.activeSession }
            try db.run("DELETE FROM sessions")
        }
    }

    func write(_ change: HistoryWrite, sessionId: String, at date: Date) throws {
        let create: Bool
        if case .start = change { create = true } else { create = false }
        guard let db = try open(create: create) else { throw HistoryError.notFound }
        try db.transaction {
            if case .start(let session) = change {
                try db.run("""
                    INSERT INTO sessions (id, started_at, activity_at, profile, selected_model, model, style, strategy, status)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, [.text(session.id), .date(session.startedAt), .date(date), .text(session.profile),
                          .text(session.selectedModel), .text(session.model), .text(session.answerStyle.rawValue),
                          .text(session.strategy), .text(session.status.rawValue)])
                return
            }
            guard try !db.fetch("SELECT id FROM sessions WHERE id = ? AND ended_at IS NULL",
                                [.text(sessionId)], { _ in true }).isEmpty else { throw HistoryError.notFound }
            try db.run("UPDATE sessions SET activity_at = max(activity_at, ?) WHERE id = ?", [.date(date), .text(sessionId)])
            switch change {
            case .start, .heartbeat: break
            case .question(let question):
                try saveQuestion(question, sessionId, db)
            case .generation(let generation, let question):
                if let question { try saveQuestion(question, sessionId, db) }
                try saveGeneration(generation, sessionId, db)
            case .finish(let status, let generation, let question):
                if let question { try saveQuestion(question, sessionId, db) }
                if let generation { try saveGeneration(generation, sessionId, db) }
                try closeUnfinishedGenerations(sessionId, at: date, status: status == .failed ? .failed : .interrupted, db)
                try end(sessionId, status, db)
            }
        }
    }

    private func open(create: Bool) throws -> HistoryDatabase? {
        if let database { return database }
        guard create || FileManager.default.fileExists(atPath: file.path) else { return nil }
        do {
            let db = try HistoryDatabase(file: file)
            try db.run("PRAGMA foreign_keys = ON; PRAGMA synchronous = FULL; PRAGMA temp_store = MEMORY;")
            let mode = try db.fetch("PRAGMA journal_mode = DELETE") { try $0.requiredText(0) }.first
            let secureDelete = try db.fetch("PRAGMA secure_delete = ON") { $0.integer(0) }.first
            // Some SQLite VFS implementations retain the private WAL index (-shm).
            // A remaining WAL data file would undermine the deletion guarantees.
            guard mode == "delete", secureDelete == 1, !hasSidecar("-wal") else { throw HistoryError.unavailable }
            let version = try db.fetch("PRAGMA user_version") { $0.integer(0) }.first ?? 0
            if version == 0 {
                try db.transaction { try db.run(Self.schema) }
            } else if version != 1 {
                throw HistoryError.unsupportedVersion(version)
            }
            try recover(db)
            database = db
            return db
        } catch let error as HistoryError {
            throw error
        } catch {
            throw HistoryError.unavailable
        }
    }

    private func hasSidecar(_ suffix: String) -> Bool {
        FileManager.default.fileExists(atPath: file.path + suffix)
    }

    private func recover(_ db: HistoryDatabase) throws {
        try db.transaction {
            // SQLite has already read the schema version and rolled back any hot journal.
            // A cold journal can survive a read or a no-op transaction. Let SQLite retire
            // it through a real DELETE-mode commit, even if all sessions are closed.
            if hasSidecar("-journal") { try db.run("PRAGMA user_version = 1") }
            let unfinished = try db.fetch("SELECT id, activity_at FROM sessions WHERE ended_at IS NULL") {
                (try $0.requiredText(0), $0.date(1))
            }
            for (id, lastActivity) in unfinished {
                try closeUnfinishedGenerations(id, at: lastActivity, status: .interrupted, db)
                try end(id, .interrupted, db)
            }
        }
    }

    private func closeUnfinishedGenerations(_ id: String, at date: Date, status: HistoryGeneration.Status,
                                            _ db: HistoryDatabase) throws {
        for var generation in try generations(id, db) where generation.status == .streaming {
            generation.status = status
            generation.endedAt = max(date, generation.startedAt)
            try saveGeneration(generation, id, db)
        }
    }

    private func end(_ id: String, _ status: HistorySession.Status, _ db: HistoryDatabase) throws {
        try db.run("UPDATE sessions SET ended_at = activity_at, status = ? WHERE id = ?",
                   [.text(status.rawValue), .text(id)])
    }

    private func saveQuestion(_ question: HistoryQuestion, _ id: String, _ db: HistoryDatabase) throws {
        try db.run("""
            INSERT INTO questions (session_id, id, original, kind) VALUES (?, ?, ?, ?)
            ON CONFLICT (session_id, id) DO UPDATE SET
                original = excluded.original, kind = coalesce(excluded.kind, questions.kind)
            """, [.text(id), .text(question.id), .text(question.original), .optionalText(question.kind)])
    }

    private func saveGeneration(_ generation: HistoryGeneration, _ id: String, _ db: HistoryDatabase) throws {
        try db.run("""
            INSERT INTO generations (session_id, id, question_id, interpreted, payload) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (session_id, id) DO UPDATE SET interpreted = excluded.interpreted, payload = excluded.payload
            """, [.text(id), .text(generation.id), .text(generation.questionId), .optionalText(generation.interpreted),
                  .blob(try encoder.encode(generation))])
    }

    private func decodeGeneration(_ row: HistoryDatabase.Row) throws -> HistoryGeneration {
        do { return try decoder.decode(HistoryGeneration.self, from: row.data(0)) }
        catch { throw HistoryError.unavailable }
    }

    private func generations(_ id: String, _ db: HistoryDatabase) throws -> [HistoryGeneration] {
        try db.fetch("SELECT payload FROM generations WHERE session_id = ? ORDER BY rowid",
                     [.text(id)], decodeGeneration)
    }

    private static let sessionSelect =
        "SELECT id, started_at, ended_at, profile, selected_model, model, style, strategy, status FROM sessions "

    private static func readSession(_ row: HistoryDatabase.Row) throws -> HistorySession {
        guard let style = SessionConfiguration.AnswerStyle(rawValue: try row.requiredText(6)),
              let status = HistorySession.Status(rawValue: try row.requiredText(8)) else { throw HistoryError.unavailable }
        return HistorySession(id: try row.requiredText(0), startedAt: row.date(1), endedAt: row.optionalDate(2),
                              profile: try row.requiredText(3), selectedModel: try row.requiredText(4),
                              model: try row.requiredText(5), answerStyle: style,
                              strategy: try row.requiredText(7), status: status)
    }

    private static let schema = """
        CREATE TABLE sessions (
            id TEXT PRIMARY KEY NOT NULL, started_at REAL NOT NULL, ended_at REAL, activity_at REAL NOT NULL,
            profile TEXT NOT NULL, selected_model TEXT NOT NULL, model TEXT NOT NULL, style TEXT NOT NULL,
            strategy TEXT NOT NULL, status TEXT NOT NULL
        );
        CREATE INDEX sessions_started ON sessions (started_at);
        CREATE TABLE questions (
            session_id TEXT NOT NULL REFERENCES sessions (id) ON DELETE CASCADE,
            id TEXT NOT NULL, original TEXT NOT NULL, kind TEXT, PRIMARY KEY (session_id, id)
        );
        CREATE TABLE generations (
            session_id TEXT NOT NULL, id TEXT NOT NULL, question_id TEXT NOT NULL, interpreted TEXT,
            payload BLOB NOT NULL, PRIMARY KEY (session_id, id),
            FOREIGN KEY (session_id, question_id) REFERENCES questions (session_id, id) ON DELETE CASCADE
        );
        CREATE INDEX generations_question ON generations (session_id, question_id);
        PRAGMA user_version = 1;
        """
}
