import Foundation

public enum TranslationTarget: String, Codable, Sendable {
    case brazilianPortuguese = "pt-BR"

    public var title: String { "Portuguese (Brazil)" }
    public var language: Locale.Language { Locale.Language(identifier: rawValue) }
}

public struct TranslationPreferences: Codable, Equatable, Sendable {
    public var enabled = false
    public var target: TranslationTarget = .brazilianPortuguese
    public var translateQuestions = true
    public var translateAnswers = true
    /// Everything the interviewer says, questions or not. Independent of answer generation.
    public var translateConversation = true

    public init() {}

    public init(from decoder: any Decoder) throws {
        let fields = try decoder.container(keyedBy: CodingKeys.self)
        enabled = try fields.decodeIfPresent(Bool.self, forKey: .enabled) ?? enabled
        target = try fields.decodeIfPresent(TranslationTarget.self, forKey: .target) ?? target
        translateQuestions = try fields.decodeIfPresent(Bool.self, forKey: .translateQuestions) ?? translateQuestions
        translateAnswers = try fields.decodeIfPresent(Bool.self, forKey: .translateAnswers) ?? translateAnswers
        translateConversation = try fields.decodeIfPresent(Bool.self, forKey: .translateConversation) ?? translateConversation
    }

    public func includes(_ part: TranslationPart) -> Bool {
        guard enabled else { return false }
        switch part {
        case .question: return translateQuestions
        case .answer: return translateAnswers
        case .conversation: return translateConversation
        }
    }
}

public enum TranslationPart: String, CaseIterable, Hashable, Sendable {
    case question, answer, conversation
}

public enum TranslationAvailability: Equatable, Sendable {
    case unchecked, installed, needsDownload, unsupported
}

public enum LocalTranslationError: Error, Equatable, Sendable {
    case resourcesUnavailable, unsupported, invalidResult, textTooLong, failed

    public var message: String {
        switch self {
        case .resourcesUnavailable: "Install the language resources before translating."
        case .unsupported: "Brazilian Portuguese translation is unavailable on this device."
        case .invalidResult, .failed: "The translation could not be completed. You can try again."
        case .textTooLong: "This text is too long to translate in Live."
        }
    }
}

public enum LiveTranslationState: Equatable, Sendable {
    case idle, queued, translating, ready(text: String, durationMs: Double), failed(LocalTranslationError)

    public var text: String? {
        if case .ready(let text, _) = self { return text }
        return nil
    }
}
