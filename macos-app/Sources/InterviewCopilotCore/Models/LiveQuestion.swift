import Observation

public enum QuestionSource: String, Codable, Sendable {
    case original, interpreted, corrected

    public var label: String { rawValue.capitalized }
}

public struct GenerationConfiguration: Codable, Sendable {
    public let profile: String
    public let model: String
    public let style: String
    public let englishLevel: String
    public let technicalDepth: String
    public var interviewType: SessionConfiguration.InterviewType? = nil
    public var provider: SessionConfiguration.Provider? = nil
}

public struct GenerationProvenance: Codable, Sendable {
    public let sourceGenerationId: String
    public let source: QuestionSource
    public let inputText: String
}

public enum LiveQuestionStatus: String, Sendable {
    case pending, generating, completed, cancelled, failed
}

public struct LiveQuestion: Identifiable {
    public let id: String
    public internal(set) var segmentIds: [String]
    public internal(set) var original: String
    public internal(set) var timestampMs: Int?
    public internal(set) var kind: String?
    public internal(set) var status: LiveQuestionStatus = .pending
    public internal(set) var generationIds: [String] = []
    public internal(set) var terminalMessage: String?
}

@MainActor
@Observable
public final class LiveGeneration: Identifiable {
    public let id: String
    public let questionId: String
    public let segmentIds: [String]
    public let original: String
    public let origin: String
    public let provenance: GenerationProvenance?
    public let configuration: GenerationConfiguration?
    public var questionUsed: String { interpreted ?? provenance?.inputText ?? original }
    public internal(set) var interpreted: String?
    public internal(set) var intents: [String] = []
    public internal(set) var status: LiveQuestionStatus = .generating
    public internal(set) var response = ""
    public internal(set) var retrieval: BackendEvent.Retrieval?
    public internal(set) var metrics: BackendEvent.Metrics?
    public internal(set) var failure: String?
    public internal(set) var inspection: AnswerInspection?
    public internal(set) var inspectionUnavailable = false
    @ObservationIgnored var inspectionExpected: Bool

    init(id: String, questionId: String, segmentIds: [String], original: String, origin: String, inspect: Bool,
         provenance: GenerationProvenance?, configuration: GenerationConfiguration?) {
        self.id = id
        self.questionId = questionId
        self.segmentIds = segmentIds
        self.original = original
        self.origin = origin
        self.provenance = provenance
        self.configuration = configuration
        inspectionExpected = inspect
    }
}
