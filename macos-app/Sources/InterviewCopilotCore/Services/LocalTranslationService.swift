import Foundation
@preconcurrency import Translation

@MainActor
public protocol LocalTranslationService: AnyObject {
    func availability(for target: TranslationTarget) async -> TranslationAvailability
    func translate(_ segments: [String], to target: TranslationTarget) async throws -> [String]
    func cancel()
}

@MainActor
public final class AppleLocalTranslationService: LocalTranslationService {
    public static let source = Locale.Language(identifier: "en-US")
    private var active: TranslationSession?

    public init() {}

    public func availability(for target: TranslationTarget) async -> TranslationAvailability {
        let availability: LanguageAvailability
        if #available(macOS 26.4, *) {
            availability = LanguageAvailability(preferredStrategy: .lowLatency)
        } else {
            availability = LanguageAvailability()
        }
        let languages = await availability.supportedLanguages
        // Pair lookup alone may silently match another regional variant.
        guard languages.contains(where: { Self.matches($0, target) }) else { return .unsupported }
        switch await availability.status(from: Self.source, to: target.language) {
        case .installed: return .installed
        case .supported: return .needsDownload
        case .unsupported: return .unsupported
        @unknown default: return .unsupported
        }
    }

    public func translate(_ segments: [String], to target: TranslationTarget) async throws -> [String] {
        try Task.checkCancellation()
        guard !segments.isEmpty else { return [] }
        let session: TranslationSession
        if #available(macOS 26.4, *) {
            session = TranslationSession(installedSource: Self.source, target: target.language, preferredStrategy: .lowLatency)
        } else {
            session = TranslationSession(installedSource: Self.source, target: target.language)
        }
        active = session
        defer { active = nil }
        guard await session.isReady else { throw LocalTranslationError.resourcesUnavailable }
        try Task.checkCancellation()
        return try await Self.translateBatch(session: session, segments: segments, target: target)
    }

    private nonisolated static func translateBatch(
        session: TranslationSession, segments: [String], target: TranslationTarget
    ) async throws -> [String] {
        let requests = segments.enumerated().map { index, text in
            TranslationSession.Request(sourceText: text, clientIdentifier: String(index))
        }
        var result = Array<String?>(repeating: nil, count: segments.count)
        for response in try await session.translations(from: requests) {
            guard Self.matches(response.targetLanguage, target),
                  let index = response.clientIdentifier.flatMap(Int.init),
                  result.indices.contains(index), result[index] == nil else { throw LocalTranslationError.invalidResult }
            result[index] = response.targetText
        }
        let ordered = result.compactMap { $0 }
        guard ordered.count == segments.count else { throw LocalTranslationError.invalidResult }
        return ordered
    }

    public func cancel() { active?.cancel() }

    private nonisolated static func matches(_ language: Locale.Language, _ target: TranslationTarget) -> Bool {
        language.languageCode == target.language.languageCode && language.region == target.language.region
    }

    public static func preparationConfiguration(for target: TranslationTarget) -> TranslationSession.Configuration {
        if #available(macOS 26.4, *) {
            return .init(source: source, target: target.language, preferredStrategy: .lowLatency)
        }
        return .init(source: source, target: target.language)
    }
}
