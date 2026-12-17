import Foundation

public struct SessionConfiguration: Codable, Equatable, Sendable {
    public enum Profile: String, CaseIterable, Identifiable, Codable, Sendable {
        case mobile, ai, hybrid
        public var id: String { rawValue }
        public var title: String {
            switch self {
            case .mobile: "Mobile"
            case .ai: "AI"
            case .hybrid: "Hybrid"
            }
        }
    }

    public enum InterviewType: String, CaseIterable, Identifiable, Codable, Sendable {
        case mixed, hr, technical, hiringManager = "hiring-manager"
        public var id: String { rawValue }
        public var title: String {
            switch self {
            case .mixed: "Mixed"
            case .hr: "HR"
            case .technical: "Technical"
            case .hiringManager: "Hiring Manager"
            }
        }
    }

    public enum Provider: String, CaseIterable, Identifiable, Codable, Sendable {
        case lmStudio = "lm-studio", openAI = "openai", anthropic
        public var id: String { rawValue }
        public var title: String {
            switch self {
            case .lmStudio: "LM Studio — Local"
            case .openAI: "OpenAI — Cloud"
            case .anthropic: "Claude — Cloud"
            }
        }
        public var isCloud: Bool { self != .lmStudio }
        public var serviceName: String { self == .anthropic ? "Claude API" : "OpenAI" }
    }

    /// The app attaches these selections only to a launch the user authorizes.
    public struct CloudSharing: Equatable, Sendable {
        public var question = true
        public var recentContext = false
        public var technicalEvidence = false
        public var professionalRecords = false

        public init() {}

        var arguments: [String] {
            var values = ["--cloud-authorized"]
            if question { values.append("--share-question") }
            if recentContext { values.append("--share-recent-context") }
            if technicalEvidence { values.append("--share-technical-evidence") }
            if professionalRecords { values.append("--share-professional-records") }
            return values
        }
    }

    public enum Model: String, CaseIterable, Identifiable, Codable, Sendable {
        case qwen9B = "qwen3.5-9b-mlx"
        case qwen27B = "qwen/qwen3.8-27b"
        public var id: String { rawValue }
        public var title: String { self == .qwen9B ? "Qwen 9B" : "Qwen 27B" }
    }

    public enum API: String, CaseIterable, Identifiable, Codable, Sendable {
        case native, openai
        public var id: String { rawValue }
        public var title: String { self == .native ? "LM Studio native" : "OpenAI-compatible" }
    }

    public enum AnswerStyle: String, CaseIterable, Identifiable, Codable, Sendable {
        case natural, talkingPoints = "talking-points", detailed
        public var id: String { rawValue }
        public var title: String {
            switch self {
            case .natural: "Natural"
            case .talkingPoints: "Talking Points"
            case .detailed: "Detailed"
            }
        }
    }

    public enum EnglishLevel: String, CaseIterable, Identifiable, Codable, Sendable {
        case b1 = "B1", b2 = "B2", c1 = "C1"
        public var id: String { rawValue }
        public var title: String { self == .b1 ? "B1 (spoken practice)" : rawValue }
    }

    public enum TechnicalDepth: String, CaseIterable, Identifiable, Codable, Sendable {
        case basic, adaptive, advanced
        public var id: String { rawValue }
        public var title: String { rawValue.capitalized }
    }

    public var profile: Profile = .mobile
    public var interviewType: InterviewType = .mixed
    public var provider: Provider = .lmStudio
    public var model: Model = .qwen9B
    public var openAIModel = "gpt-5.4-mini"
    public var anthropicModel = "claude-sonnet-5-5"
    public var openAIMaxOutputTokens = 1024
    public var openAIMaxCalls = 10
    public var cloudSharing: CloudSharing?
    public var generationModel: String {
        switch provider {
        case _ where demo, .lmStudio: model.rawValue
        case .openAI: openAIModel.trimmingCharacters(in: .whitespacesAndNewlines)
        case .anthropic: anthropicModel.trimmingCharacters(in: .whitespacesAndNewlines)
        }
    }

    var hasValidCloudLimits: Bool { (16...128_000).contains(openAIMaxOutputTokens) && openAIMaxCalls > 0 }

    static func validOpenAIModel(_ model: String) -> Bool {
        func alphanumeric(_ value: UInt8) -> Bool {
            (48...57).contains(value) || (65...90).contains(value) || (97...122).contains(value)
        }
        guard let first = model.utf8.first, alphanumeric(first) else { return false }
        return model.utf8.allSatisfy { alphanumeric($0) || [45, 46, 58, 95].contains($0) }
    }
    public var api: API = .native
    public var endpoint = "http://127.0.0.1:1234/v1"
    public var autoQuestion = false
    public var normalizeTechnicalTerms = true
    public var questionSilenceMS: Double = 850
    public var audioSourceId = "system"
    public var rag = true
    public var answerStyle: AnswerStyle = .natural
    public var englishLevel: EnglishLevel = .c1
    public var technicalDepth: TechnicalDepth = .adaptive
    public var translation = TranslationPreferences()
    public var demo = false
    public var inspectAnswers = false
    public var project: URL?
    public var launcher: URL?
    public var candidate: URL?
    public var jobDescription: URL?

    public init() {}

    private enum CodingKeys: String, CodingKey {
        case profile, interviewType, provider, model, api, endpoint, autoQuestion, normalizeTechnicalTerms, questionSilenceMS
        case audioSourceId, rag, answerStyle, englishLevel, technicalDepth, translation, project, launcher, candidate, jobDescription
        case openAIModel, openAIMaxOutputTokens, openAIMaxCalls, anthropicModel
    }

    public init(from decoder: any Decoder) throws {
        let fields = try decoder.container(keyedBy: CodingKeys.self)
        func read<T: Decodable>(_ key: CodingKeys, _ fallback: T) -> T {
            (try? fields.decode(T.self, forKey: key)) ?? fallback
        }
        profile = read(.profile, profile)
        interviewType = read(.interviewType, interviewType)
        provider = read(.provider, provider)
        model = read(.model, model)
        openAIModel = read(.openAIModel, openAIModel)
        anthropicModel = read(.anthropicModel, anthropicModel)
        openAIMaxOutputTokens = read(.openAIMaxOutputTokens, openAIMaxOutputTokens)
        openAIMaxCalls = read(.openAIMaxCalls, openAIMaxCalls)
        api = read(.api, api)
        endpoint = read(.endpoint, endpoint)
        autoQuestion = read(.autoQuestion, autoQuestion)
        normalizeTechnicalTerms = read(.normalizeTechnicalTerms, normalizeTechnicalTerms)
        questionSilenceMS = read(.questionSilenceMS, questionSilenceMS)
        audioSourceId = read(.audioSourceId, audioSourceId)
        rag = read(.rag, rag)
        answerStyle = read(.answerStyle, answerStyle)
        englishLevel = read(.englishLevel, englishLevel)
        technicalDepth = read(.technicalDepth, technicalDepth)
        translation = read(.translation, translation)
        project = read(.project, project)
        launcher = read(.launcher, launcher)
        candidate = read(.candidate, candidate)
        jobDescription = read(.jobDescription, jobDescription)
    }

    static func localEndpoint(_ value: String) -> String? {
        guard var url = URLComponents(string: value.trimmingCharacters(in: .whitespacesAndNewlines)),
              url.scheme?.lowercased() == "http", let host = url.host?.lowercased(),
              ["127.0.0.1", "localhost", "::1", "[::1]"].contains(host),
              url.user == nil, url.password == nil, url.query == nil, url.fragment == nil,
              url.port.map({ (1...65535).contains($0) }) ?? true else { return nil }
        switch url.percentEncodedPath {
        case "", "/", "/v1", "/v1/": url.path = "/v1"
        case "/api/v1", "/api/v1/": url.path = "/api/v1"
        default: return nil
        }
        url.scheme = "http"
        return url.string
    }

    static func localFile(_ url: URL) -> Bool {
        url.isFileURL && url.baseURL == nil && url.path.hasPrefix("/")
            && (url.host == nil || url.host == "localhost")
            && url.user == nil && url.password == nil && url.query == nil && url.fragment == nil
    }

    static func validAudioSource(_ id: String) -> Bool {
        if id == "system" { return true }
        let parts = id.split(separator: ":", omittingEmptySubsequences: false)
        if parts.count == 2, parts[0] == "app" {
            return !parts[1].isEmpty && parts[1].utf8.allSatisfy {
                (48...57).contains($0) || (65...90).contains($0) || (97...122).contains($0)
                    || [45, 46, 95].contains($0)
            }
        }
        if parts.count == 4, parts[0] == "process",
           let pid = Int32(parts[1]), pid > 0, let seconds = UInt64(parts[2]), seconds > 0,
           let microseconds = UInt64(parts[3]), microseconds < 1_000_000 {
            return true
        }
        return false
    }
}
