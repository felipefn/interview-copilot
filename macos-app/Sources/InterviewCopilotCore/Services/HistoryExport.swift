import Darwin
import Foundation

public enum HistoryExport {
    public enum Format: String, CaseIterable, Identifiable, Sendable {
        case markdown, jsonl
        public var id: String { rawValue }
        public var title: String { self == .markdown ? "Markdown" : "JSON Lines" }
        public var fileExtension: String { self == .markdown ? "md" : "jsonl" }
    }

    public static func make(_ detail: HistoryDetail, format: Format, anonymized: Bool) throws -> Data {
        switch format {
        case .markdown: Data(markdown(detail, anonymized: anonymized).utf8)
        case .jsonl: try jsonLines(detail, anonymized: anonymized)
        }
    }

    public static func write(_ detail: HistoryDetail, format: Format, anonymized: Bool, to url: URL) throws {
        try writePrivate(try make(detail, format: format, anonymized: anonymized), to: url)
    }

    static func writePrivate(_ data: Data, to url: URL) throws {
        let temporary = url.deletingLastPathComponent().appending(path: ".interview-export-\(UUID())")
        let fd = open(temporary.path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw HistoryError.unavailable }
        defer { try? FileManager.default.removeItem(at: temporary) }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        try handle.write(contentsOf: data)
        try handle.close()
        guard rename(temporary.path, url.path) == 0 else { throw HistoryError.unavailable }
    }

    private static func jsonLines(_ detail: HistoryDetail, anonymized: Bool) throws -> Data {
        let encoder = JSONEncoder()
        encoder.dateEncodingStrategy = .iso8601
        func object(_ value: some Encodable) throws -> [String: Any] {
            guard let dictionary = try JSONSerialization.jsonObject(with: encoder.encode(value)) as? [String: Any] else {
                throw HistoryError.unavailable
            }
            return dictionary
        }
        func line(_ type: String, _ payload: [String: Any]) throws -> Data {
            var data = try JSONSerialization.data(withJSONObject: [
                "version": 1, "type": type, "anonymized": anonymized, "payload": payload,
            ], options: [.sortedKeys])
            data.append(10)
            return data
        }

        var session = try object(detail.session)
        session["durationSeconds"] = detail.session.duration
        session["questionCount"] = detail.questions.count
        session["medianEndToEndMs"] = detail.medianLatencyMs
        session["cancelledCount"] = detail.cancelledCount
        if anonymized {
            for key in ["id", "startedAt", "endedAt"] { session.removeValue(forKey: key) }
        }
        var data = try line("session", session)
        let generations = Dictionary(grouping: detail.generations, by: \.questionId)
        for (index, question) in detail.questions.enumerated() {
            var payload = try object(question)
            payload["number"] = index + 1
            if anonymized { payload.removeValue(forKey: "id") }
            payload["generations"] = try (generations[question.id] ?? []).map { generation in
                var answer = try object(generation)
                guard anonymized else { return answer }
                for key in ["id", "questionId", "startedAt", "endedAt"] { answer.removeValue(forKey: key) }
                if var provenance = answer["provenance"] as? [String: Any] {
                    provenance.removeValue(forKey: "sourceGenerationId")
                    answer["provenance"] = provenance
                }
                if var metrics = answer["metrics"] as? [String: Any] {
                    metrics.removeValue(forKey: "citedSourceIds")
                    answer["metrics"] = metrics
                }
                if var retrieval = answer["retrieval"] as? [String: Any],
                   let sources = retrieval["sources"] as? [[String: Any]] {
                    let cited = Set(generation.metrics?.citedSourceIds ?? [])
                    retrieval["sources"] = sources.map { value in
                        var source = value
                        if let id = source.removeValue(forKey: "chunkId") as? String { source["cited"] = cited.contains(id) }
                        return source
                    }
                    answer["retrieval"] = retrieval
                }
                return answer
            }
            data.append(try line("question", payload))
        }
        return data
    }

    private static func markdown(_ detail: HistoryDetail, anonymized: Bool) -> String {
        let session = detail.session
        var lines = ["# Interview Copilot practice session", ""]
        if anonymized {
            lines += ["Identifying metadata omitted. Review free text for sensitive information before sharing.", ""]
        } else {
            lines += ["- Session ID: \(session.id)", "- Started: \(session.startedAt.ISO8601Format())"]
            if let endedAt = session.endedAt { lines.append("- Ended: \(endedAt.ISO8601Format())") }
        }
        lines += [
            "- Status: \(session.status.rawValue)", "- Profile: \(session.profile)", "- Model: \(session.model)",
            "- Answer style: \(session.answerStyle.title)", "- Retrieval: \(session.strategy)",
            "- Duration: \(number(session.duration, unit: "s"))", "- Questions: \(detail.questions.count)",
            "- Median end-to-end latency: \(number(detail.medianLatencyMs, unit: "ms"))",
            "- Cancelled generations: \(detail.cancelledCount)", "",
        ]
        let generations = Dictionary(grouping: detail.generations, by: \.questionId)
        for (index, question) in detail.questions.enumerated() {
            lines += ["## Question \(index + 1)", ""]
            if !anonymized { lines.append("- Question ID: \(question.id)") }
            if let kind = question.kind { lines.append("- Detected as: \(kind)") }
            lines += ["", "### Original", "", fenced(question.original), ""]
            let answers = generations[question.id] ?? []
            if answers.isEmpty { lines += ["No answer generated.", ""] }
            for (index, generation) in answers.enumerated() {
                lines += markdown(generation, number: index + 1, anonymized: anonymized)
            }
        }
        return lines.joined(separator: "\n") + "\n"
    }

    private static func markdown(_ generation: HistoryGeneration, number index: Int, anonymized: Bool) -> [String] {
        var lines = ["### Answer \(index)", "", "- Status: \(generation.status.rawValue)", "- Trigger: \(generation.origin)"]
        if !anonymized {
            lines += ["- Generation ID: \(generation.id)", "- Started: \(generation.startedAt.ISO8601Format())"]
            if let endedAt = generation.endedAt { lines.append("- Ended: \(endedAt.ISO8601Format())") }
        }
        if !generation.intents.isEmpty { lines.append("- Intents: \(generation.intents.joined(separator: ", "))") }
        if let config = generation.configuration {
            lines.append("- Configuration: \(config.profile) · \(config.model) · \(config.style) · \(config.englishLevel) · \(config.technicalDepth)")
            if let type = config.interviewType { lines.append("- Interview type: \(type.title)") }
        }
        if let provenance = generation.provenance {
            lines.append("- Question source: \(provenance.source.rawValue)")
            if !anonymized { lines.append("- Source generation ID: \(provenance.sourceGenerationId)") }
            lines += ["", "#### Generation input", "", fenced(provenance.inputText)]
        }
        if let interpreted = generation.interpreted { lines += ["", "#### Question used", "", fenced(interpreted)] }
        lines += ["", "#### Response", "", generation.response.isEmpty ? "No response text." : fenced(generation.response), ""]

        if let retrieval = generation.retrieval {
            let strategy = retrieval.fallback ? "\(retrieval.strategy) (fallback)" : retrieval.strategy
            lines += ["#### Technical sources", "", "\(strategy) · \(retrieval.chunksUsed)/\(retrieval.chunksRetrieved) used"]
            for source in retrieval.sources ?? [] {
                var labels = [source.title, source.section, source.category, source.used ? "used" : "retrieved"]
                if generation.metrics?.citedSourceIds?.contains(source.chunkId) == true { labels.append("cited, support unverified") }
                if !anonymized { labels.append(source.chunkId) }
                lines.append("- " + labels.filter { !$0.isEmpty }.joined(separator: " · "))
            }
            lines.append("")
        }
        if let metrics = generation.metrics {
            lines += ["#### Latency", ""] + metrics.latencies.map { "- \($0.label): \(number($0.milliseconds, unit: "ms"))" } + [""]
        }
        lines += ["#### Human feedback", ""]
        if let rating = generation.feedback {
            lines += [
                "- Technical accuracy: \(rating.technicalAccuracy)/5", "- Spoken naturalness: \(rating.spokenNaturalness)/5",
                "- Relevance: \(rating.relevance)/5", "- Completeness: \(rating.completeness)/5", "",
            ]
            if let notes = rating.notes { lines += [fenced(notes), ""] }
        } else {
            lines += ["Not yet rated.", ""]
        }
        return lines
    }

    private static func fenced(_ text: String) -> String {
        var fence = "```"
        while text.contains(fence) { fence.append("`") }
        return "\(fence)text\n\(text)\n\(fence)"
    }

    private static func number(_ value: Double?, unit: String) -> String {
        guard let value else { return "Unavailable" }
        return String(format: "%.2f %@", locale: Locale(identifier: "en_US_POSIX"), value, unit)
    }
}
