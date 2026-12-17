import Foundation

public struct BackendCommand: Codable, Sendable {
    public enum Kind: String, Codable, Sendable {
        case start = "session.start"
        case request = "answer.request"
        case regenerate = "answer.regenerate"
        case cancel = "answer.cancel"
        case stop = "session.stop"
    }

    public let version: Int
    public let type: Kind
    public let requestId: String
    public let regeneration: Regeneration?

    public struct Regeneration: Codable, Sendable {
        public let generationId: String
        public let source: QuestionSource
        public let correction: String?
    }

    public init(_ type: Kind, requestId: String = UUID().uuidString, regeneration: Regeneration? = nil) {
        self.version = 1
        self.type = type
        self.requestId = requestId
        self.regeneration = regeneration
    }

    public func line() throws -> Data {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        var data = try encoder.encode(self)
        data.append(10)
        return data
    }
}

public struct BackendEvent: Codable, Sendable {
    public struct Session: Codable, Sendable {
        public let profile: String
        public let model: String
        public let strategy: String
        public let autoQuestion: Bool
        public var audioSource: AudioSourceOption? = nil
        public var interviewType: SessionConfiguration.InterviewType? = nil
    }

    public struct Transcript: Codable, Sendable {
        public let text: String
        public let timestampMs: Int
        public let final: Bool
    }

    public struct Question: Codable, Sendable {
        public let text: String
        public let kind: String
        public let reason: String
        public let segmentIds: [String]
        public let deferred: Bool
        public var replacesSegmentIds: [String]? = nil
        public var questionId: String? = nil
        public var timestampMs: Int? = nil
    }

    public struct Generation: Codable, Sendable {
        public let origin: String
        public let segmentIds: [String]
        public var questionId: String? = nil
        public var original: String? = nil
        public var timestampMs: Int? = nil
        public var provenance: GenerationProvenance? = nil
        public var configuration: GenerationConfiguration? = nil
    }

    public struct Source: Codable, Identifiable, Sendable {
        public let chunkId: String
        public let title: String
        public let section: String
        public let category: String
        public let used: Bool

        public var id: String { chunkId }
    }

    public struct Retrieval: Codable, Sendable {
        public let strategy: String
        public let fallback: Bool
        public let chunksRetrieved: Int
        public let chunksUsed: Int
        public let professionalRecordsRetrieved: Int
        public let professionalRecordsUsed: Int
        /// Optional metadata added to v1. Older backends only send counts.
        public let sources: [Source]?
    }

    public struct CloudMetrics: Codable, Sendable {
        public let inputTokens: Int?
        public let outputTokens: Int?
        public let reasoningTokens: Int?
        public let estimatedCostUsd: Double?
        public let sessionEstimatedCostUsd: Double?
        public let calls: Int
        public let callLimit: Int
        public let pricedCalls: Int
    }

    public struct Metrics: Codable, Sendable {
        public let technicalRetrievalMs: Double?
        public let professionalRetrievalMs: Double?
        public let contextMs: Double?
        public let firstVisibleMs: Double?
        public let generationMs: Double?
        public let endToEndMs: Double
        public let questionUnderstandingMs: Double?
        public var citedSourceIds: [String]? = nil
        public var cloud: CloudMetrics? = nil
    }

    public struct Failure: Codable, Sendable {
        public let code: String
        public let message: String
        public let fatal: Bool
    }

    public struct InspectionPart: Codable, Sendable {
        public let index: Int
        public let final: Bool
        public let text: String
        public let unavailable: Bool
    }

    public enum Payload: Sendable {
        case ready
        case starting
        case started(Session)
        case stopped(reason: String)
        case partial(Transcript)
        case final(Transcript)
        case detected(Question)
        case normalized(String)
        case retrieval(Retrieval)
        case answerStarted(Generation)
        case delta(String)
        case metrics(Metrics)
        case inspection(InspectionPart)
        case completed
        case cancelled(reason: String, requestId: String?)
        case failure(Failure)
    }

    public let version: Int
    public let sessionId: String
    public let seq: Int
    public let requestId: String?
    public let generationId: String?
    public let segmentId: String?
    public let questionIntents: [String]?
    public let payload: Payload

    public init(
        sessionId: String, seq: Int, requestId: String? = nil, generationId: String? = nil,
        segmentId: String? = nil, questionIntents: [String]? = nil, payload: Payload
    ) {
        self.version = 1
        self.sessionId = sessionId
        self.seq = seq
        self.requestId = requestId
        self.generationId = generationId
        self.segmentId = segmentId
        self.questionIntents = questionIntents
        self.payload = payload
    }

    private enum Keys: String, CodingKey {
        case version, type, sessionId, seq, requestId, generationId, segmentId, payload
    }

    private enum Kind: String, Codable {
        case ready = "session.ready"
        case starting = "session.starting"
        case started = "session.started"
        case stopped = "session.stopped"
        case partial = "transcription.partial"
        case final = "transcription.final"
        case detected = "question.detected"
        case normalized = "question.normalized"
        case retrieval = "retrieval.completed"
        case answerStarted = "answer.started"
        case delta = "answer.delta"
        case metrics = "answer.metrics"
        case inspection = "answer.inspection"
        case completed = "answer.completed"
        case cancelled = "answer.cancelled"
        case failure = "error"
    }

    private struct Empty: Codable {}
    private struct TextPayload: Codable { let text: String; var intents: [String]? = nil }
    private struct ReasonPayload: Codable { let reason: String }
    private struct CancelPayload: Codable { let reason: String; let cancelRequestId: String? }

    public init(from decoder: any Decoder) throws {
        let data = try decoder.container(keyedBy: Keys.self)
        version = try data.decode(Int.self, forKey: .version)
        guard version == 1 else { throw BackendProtocolError.unsupportedVersion(version) }
        sessionId = try data.decode(String.self, forKey: .sessionId)
        seq = try data.decode(Int.self, forKey: .seq)
        requestId = try data.decodeIfPresent(String.self, forKey: .requestId)
        generationId = try data.decodeIfPresent(String.self, forKey: .generationId)
        segmentId = try data.decodeIfPresent(String.self, forKey: .segmentId)
        var intents: [String]?
        switch try data.decode(Kind.self, forKey: .type) {
        case .ready: _ = try data.decode(Empty.self, forKey: .payload); payload = .ready
        case .starting: _ = try data.decode(Empty.self, forKey: .payload); payload = .starting
        case .started: payload = .started(try data.decode(Session.self, forKey: .payload))
        case .stopped: payload = .stopped(reason: try data.decode(ReasonPayload.self, forKey: .payload).reason)
        case .partial: payload = .partial(try data.decode(Transcript.self, forKey: .payload))
        case .final: payload = .final(try data.decode(Transcript.self, forKey: .payload))
        case .detected: payload = .detected(try data.decode(Question.self, forKey: .payload))
        case .normalized:
            let question = try data.decode(TextPayload.self, forKey: .payload)
            intents = question.intents
            payload = .normalized(question.text)
        case .retrieval: payload = .retrieval(try data.decode(Retrieval.self, forKey: .payload))
        case .answerStarted: payload = .answerStarted(try data.decode(Generation.self, forKey: .payload))
        case .delta: payload = .delta(try data.decode(TextPayload.self, forKey: .payload).text)
        case .metrics: payload = .metrics(try data.decode(Metrics.self, forKey: .payload))
        case .inspection: payload = .inspection(try data.decode(InspectionPart.self, forKey: .payload))
        case .completed: _ = try data.decode(Empty.self, forKey: .payload); payload = .completed
        case .cancelled:
            let cancellation = try data.decode(CancelPayload.self, forKey: .payload)
            payload = .cancelled(reason: cancellation.reason, requestId: cancellation.cancelRequestId)
        case .failure: payload = .failure(try data.decode(Failure.self, forKey: .payload))
        }
        questionIntents = intents
    }

    public func encode(to encoder: any Encoder) throws {
        var data = encoder.container(keyedBy: Keys.self)
        try data.encode(version, forKey: .version)
        try data.encode(sessionId, forKey: .sessionId)
        try data.encode(seq, forKey: .seq)
        try data.encodeIfPresent(requestId, forKey: .requestId)
        try data.encodeIfPresent(generationId, forKey: .generationId)
        try data.encodeIfPresent(segmentId, forKey: .segmentId)
        switch payload {
        case .ready: try Self.encode(.ready, Empty(), into: &data)
        case .starting: try Self.encode(.starting, Empty(), into: &data)
        case .started(let value): try Self.encode(.started, value, into: &data)
        case .stopped(let reason): try Self.encode(.stopped, ReasonPayload(reason: reason), into: &data)
        case .partial(let value): try Self.encode(.partial, value, into: &data)
        case .final(let value): try Self.encode(.final, value, into: &data)
        case .detected(let value): try Self.encode(.detected, value, into: &data)
        case .normalized(let text): try Self.encode(.normalized, TextPayload(text: text, intents: questionIntents), into: &data)
        case .retrieval(let value): try Self.encode(.retrieval, value, into: &data)
        case .answerStarted(let value): try Self.encode(.answerStarted, value, into: &data)
        case .delta(let text): try Self.encode(.delta, TextPayload(text: text), into: &data)
        case .metrics(let value): try Self.encode(.metrics, value, into: &data)
        case .inspection(let value): try Self.encode(.inspection, value, into: &data)
        case .completed: try Self.encode(.completed, Empty(), into: &data)
        case .cancelled(let reason, let id):
            try Self.encode(.cancelled, CancelPayload(reason: reason, cancelRequestId: id), into: &data)
        case .failure(let value): try Self.encode(.failure, value, into: &data)
        }
    }

    private static func encode<T: Encodable>(
        _ kind: Kind, _ value: T, into data: inout KeyedEncodingContainer<Keys>
    ) throws {
        try data.encode(kind, forKey: .type)
        try data.encode(value, forKey: .payload)
    }
}

public enum BackendProtocolError: LocalizedError, Equatable {
    case unsupportedVersion(Int)
    case invalidEvent
    case oversizedLine
    case truncatedLine
    case invalidSequence

    public var errorDescription: String? {
        switch self {
        case .unsupportedVersion(let version): "Backend protocol v\(version) is unsupported. This app expects v1."
        case .invalidEvent: "The backend sent an invalid session event."
        case .oversizedLine: "A backend event exceeded the supported line size."
        case .truncatedLine: "The backend exited in the middle of a JSON event."
        case .invalidSequence: "The backend sent events out of order or from a different session."
        }
    }
}

public struct JSONLineFramer {
    private var pending = Data()
    private let maxBytes: Int

    public init(maxBytes: Int = 1_048_576) { self.maxBytes = maxBytes }

    mutating func receive(_ chunk: Data, line: (Data) throws -> Void) throws {
        var start = chunk.startIndex
        while let end = chunk[start...].firstIndex(of: 10) {
            try append(chunk[start..<end])
            let frame = pending
            pending.removeAll(keepingCapacity: true)
            try line(frame)
            start = chunk.index(after: end)
        }
        try append(chunk[start...])
    }

    public func finish() throws {
        if !pending.isEmpty { throw BackendProtocolError.truncatedLine }
    }

    private mutating func append(_ bytes: Data) throws {
        guard pending.count + bytes.count <= maxBytes else { throw BackendProtocolError.oversizedLine }
        pending.append(bytes)
    }
}

public struct BackendEventDecoder {
    private var framer: JSONLineFramer
    private let decoder = JSONDecoder()

    public init(maxBytes: Int = 1_048_576) {
        framer = JSONLineFramer(maxBytes: maxBytes)
        decoder.keyDecodingStrategy = .convertFromSnakeCase
    }

    public mutating func receive(_ chunk: Data, event: (BackendEvent) throws -> Void) throws {
        let decoder = self.decoder
        try framer.receive(chunk) { line in
            let decoded: BackendEvent
            do {
                decoded = try decoder.decode(BackendEvent.self, from: line)
            } catch let error as BackendProtocolError {
                throw error
            } catch {
                throw BackendProtocolError.invalidEvent
            }
            try event(decoded)
        }
    }

    public func finish() throws { try framer.finish() }
}
