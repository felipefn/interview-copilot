import Foundation

public struct AnswerInspection: Sendable {
    public struct Section: Identifiable, Sendable {
        public let id: String
        public let text: String
    }

    public let generationID: String
    public let status: String
    public let sections: [Section]
    private let data: Data

    init(data: Data, sessionID: String, generationID: String, displayedResponse: String) throws {
        guard var report = try JSONSerialization.jsonObject(with: data) as? [String: Any],
              report["schema_version"] as? Int == 1, report["session_id"] as? String == sessionID,
              report["generation_id"] as? String == generationID, let status = report["status"] as? String,
              var output = report["output"] as? [String: Any] else { throw BackendProtocolError.invalidEvent }
        let key = ProcessInfo.processInfo.environment["IC_LMSTUDIO_API_KEY"]?
            .trimmingCharacters(in: .whitespacesAndNewlines) ?? ""
        let displayed = key.isEmpty ? displayedResponse : displayedResponse.replacingOccurrences(of: key, with: "[redacted]")
        output["displayed_text"] = displayed
        report["output"] = output
        self.generationID = generationID
        self.status = status
        self.data = try JSONSerialization.data(withJSONObject: report, options: [.prettyPrinted, .sortedKeys])

        func json(_ data: Any?) -> String? {
            guard let data, let encoded = try? JSONSerialization.data(withJSONObject: data, options: [.prettyPrinted, .sortedKeys]) else { return nil }
            return String(decoding: encoded, as: UTF8.self)
        }
        let question: [String: Any] = [
            "session_id": sessionID, "question_id": report["question_id"] ?? NSNull(), "generation_id": generationID,
            "profile": report["profile"] ?? NSNull(), "answer_style": report["answer_style"] ?? NSNull(),
            "english_level": report["english_level"] ?? NSNull(),
            "technical_depth": report["technical_depth"] ?? NSNull(),
            "interview_type": report["interview_type"] ?? NSNull(),
            "question": report["question"] ?? NSNull(),
        ]
        let prompt = report["prompt"] as? [String: Any]
        let messages = prompt?["messages"] as? [[String: String]]
        sections = [
            ("Question", json(question)),
            ("Generation settings", json(report["model"])),
            ("Retrieval and scores", json(report["retrieval"])),
            ("Professional grounding", (report["professional_grounding"] as? [String: Any]).flatMap { json($0) }),
            ("System prompt", prompt?["system_prompt"] as? String),
            ("User message sent", messages?.first(where: { $0["role"] == "user" })?["content"]),
            ("Rendered prompt (local SDK)", prompt?["rendered_prompt"] as? String ?? "Unavailable for this generation."),
            ("Raw visible model output", output["raw_visible_model_text"] as? String),
            ("Displayed answer", displayed),
            ("Output transformations", json(output["transformations"])),
            ("Tokens", json(report["tokens"])),
            ("Latencies (ms)", json(report["latency_ms"])),
        ].compactMap { title, value in value.map { Section(id: title, text: $0) } }
    }

    public func write(to url: URL) throws {
        try HistoryExport.writePrivate(data, to: url)
    }
}
