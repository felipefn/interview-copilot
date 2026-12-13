import Foundation

public struct HistorySession: Identifiable, Codable, Sendable {
    public enum Status: String, Codable, Sendable {
        case active, completed, interrupted, failed
    }

    public let id: String
    public let startedAt: Date
    public let endedAt: Date?
    public let profile: String
    public let selectedModel: String
    public let model: String
    public let answerStyle: SessionConfiguration.AnswerStyle
    public let strategy: String
    public let status: Status

    public var duration: TimeInterval? { endedAt.map { max(0, $0.timeIntervalSince(startedAt)) } }
}

public struct HistoryQuestion: Identifiable, Codable, Sendable {
    public let id: String
    public let original: String
    public let kind: String?
}

public struct HistoryGeneration: Identifiable, Codable, Sendable {
    public enum Status: String, Codable, Sendable {
        case streaming, completed, cancelled, failed, interrupted
    }

    public let id: String
    public let questionId: String
    public let startedAt: Date
    public var endedAt: Date?
    public let origin: String
    public var status: Status = .streaming
    public var interpreted: String?
    public var provenance: GenerationProvenance?
    public var configuration: GenerationConfiguration?
    public var intents: [String] = []
    public var response: String = ""
    public var retrieval: HistoryRetrieval?
    public var metrics: BackendEvent.Metrics?
    public var feedback: HumanFeedback?
}

public struct HistoryRetrieval: Codable, Sendable {
    public let strategy: String
    public let fallback: Bool
    public let chunksRetrieved: Int
    public let chunksUsed: Int
    public let sources: [BackendEvent.Source]?

    init(_ event: BackendEvent.Retrieval) {
        strategy = event.strategy
        fallback = event.fallback
        chunksRetrieved = event.chunksRetrieved
        chunksUsed = event.chunksUsed
        sources = event.sources
    }
}

public struct HumanFeedback: Codable, Equatable, Sendable {
    public let technicalAccuracy: Int
    public let spokenNaturalness: Int
    public let relevance: Int
    public let completeness: Int
    public let notes: String?

    public init(technicalAccuracy: Int, spokenNaturalness: Int, relevance: Int, completeness: Int, notes: String?) {
        self.technicalAccuracy = technicalAccuracy
        self.spokenNaturalness = spokenNaturalness
        self.relevance = relevance
        self.completeness = completeness
        self.notes = notes?.trimmingCharacters(in: .whitespacesAndNewlines).nilIfEmpty
    }

    var isValid: Bool { [technicalAccuracy, spokenNaturalness, relevance, completeness].allSatisfy { (1...5).contains($0) } }
}

public struct HistoryDetail: Sendable {
    public let session: HistorySession
    public let questions: [HistoryQuestion]
    public let generations: [HistoryGeneration]

    public var medianLatencyMs: Double? {
        let times = generations.filter { $0.status == .completed }.compactMap { $0.metrics?.endToEndMs }.sorted()
        guard !times.isEmpty else { return nil }
        let middle = times.count / 2
        return times.count.isMultiple(of: 2) ? (times[middle - 1] + times[middle]) / 2 : times[middle]
    }

    public var cancelledCount: Int { generations.count(where: { $0.status == .cancelled }) }
}

public extension BackendEvent.Metrics {
    var latencies: [(label: String, milliseconds: Double)] {
        let measurements: [(String, Double?)] = [
            ("First visible token", firstVisibleMs), ("Generation", generationMs), ("End to end", endToEndMs),
            ("Technical retrieval", technicalRetrievalMs), ("Professional retrieval", professionalRetrievalMs),
            ("Context", contextMs), ("Question understanding", questionUnderstandingMs),
        ]
        return measurements.compactMap { label, value in value.map { (label, $0) } }
    }
}

public struct HistoryFilter: Equatable, Sendable {
    public var profile: String?
    public var model: String?
    public var from: Date?
    public var until: Date?
    public var question = ""

    public init() {}
}

public enum HistoryError: LocalizedError, Equatable {
    case unavailable, unsupportedVersion(Int), activeSession, notFound, invalidFeedback

    public var errorDescription: String? {
        switch self {
        case .unavailable: "Local history is unavailable. Check storage access and whether another copy of the app is open."
        case .unsupportedVersion(let version): "This app cannot open history schema v\(version)."
        case .activeSession: "Stop the practice session before deleting its history."
        case .notFound: "The saved session or response is no longer available."
        case .invalidFeedback: "Choose a rating from 1 to 5 for each criterion."
        }
    }
}

private extension String {
    var nilIfEmpty: String? { isEmpty ? nil : self }
}
