import Foundation

public struct SessionConfiguration: Sendable {
    public enum Profile: String, CaseIterable, Identifiable, Sendable {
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

    public enum Model: String, CaseIterable, Identifiable, Sendable {
        case qwen9B = "qwen3.5-9b-mlx"
        case qwen27B = "qwen/qwen3.8-27b"
        public var id: String { rawValue }
        public var title: String { self == .qwen9B ? "Qwen 9B" : "Qwen 27B" }
    }

    public enum API: String, CaseIterable, Identifiable, Sendable {
        case native, openai
        public var id: String { rawValue }
        public var title: String { self == .native ? "LM Studio native" : "OpenAI-compatible" }
    }

    public enum AnswerStyle: String, CaseIterable, Identifiable, Sendable {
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

    public var profile: Profile = .mobile
    public var model: Model = .qwen9B
    public var api: API = .native
    public var endpoint = "http://127.0.0.1:1234/v1"
    public var autoQuestion = false
    public var rag = true
    public var answerStyle: AnswerStyle = .natural
    public var demo = false
    public var project: URL?
    public var launcher: URL?
    public var candidate: URL?
    public var jobDescription: URL?

    public init() {}
}
