import Foundation

public struct PracticeSettings: Codable, Equatable, Sendable {
    public static let defaultTextSize: Double = 15
    public static let textSizeRange: ClosedRange<Double> = 12...25

    public var session: SessionConfiguration
    public var textSize: Double
    public var historyEnabled: Bool

    public init(session: SessionConfiguration = .init(), textSize: Double = Self.defaultTextSize, historyEnabled: Bool = false) {
        self.session = session
        self.textSize = textSize
        self.historyEnabled = historyEnabled
    }

    private enum CodingKeys: String, CodingKey { case session, textSize, historyEnabled }

    public init(from decoder: any Decoder) throws {
        let fields = try decoder.container(keyedBy: CodingKeys.self)
        session = try fields.decodeIfPresent(SessionConfiguration.self, forKey: .session) ?? .init()
        textSize = (try? fields.decode(Double.self, forKey: .textSize)) ?? Self.defaultTextSize
        historyEnabled = (try? fields.decode(Bool.self, forKey: .historyEnabled)) ?? false
    }

    fileprivate func validated(fallingBackTo fallback: Self) -> Self {
        var result = self
        result.session.demo = false
        result.session.inspectAnswers = false
        result.session.endpoint = SessionConfiguration.localEndpoint(session.endpoint) ?? fallback.session.endpoint
        if !SessionConfiguration.validAudioSource(session.audioSourceId) {
            result.session.audioSourceId = fallback.session.audioSourceId
        }
        if !session.questionSilenceMS.isFinite || session.questionSilenceMS <= 0 {
            result.session.questionSilenceMS = fallback.session.questionSilenceMS
        }
        let references: [WritableKeyPath<SessionConfiguration, URL?>] = [
            \.project, \.launcher, \.candidate, \.jobDescription,
        ]
        for reference in references {
            if let url = session[keyPath: reference], !SessionConfiguration.localFile(url) {
                result.session[keyPath: reference] = fallback.session[keyPath: reference]
            }
        }
        result.textSize = textSize.isFinite
            ? min(max(textSize, Self.textSizeRange.lowerBound), Self.textSizeRange.upperBound)
            : fallback.textSize
        return result
    }
}

@MainActor
public struct SettingsStore {
    private struct Record: Codable {
        let version: Int
        let settings: PracticeSettings
    }

    public enum StoreError: LocalizedError, Equatable {
        case invalidData
        case unsupportedVersion(Int)

        public var errorDescription: String? {
            switch self {
            case .invalidData: "Saved preferences could not be read. Defaults are being used."
            case .unsupportedVersion(let version):
                "Saved preferences use unsupported version \(version). Restore Defaults to replace them."
            }
        }
    }

    static let key = "interview-copilot.settings"
    private static let version = 1
    private let defaults: UserDefaults

    public init(defaults: UserDefaults = .standard) {
        self.defaults = defaults
    }

    public func load() throws -> PracticeSettings {
        guard let stored = defaults.object(forKey: Self.key) else { return .init() }
        struct Header: Decodable { let version: Int }
        let decoder = JSONDecoder()
        guard let data = stored as? Data, let header = try? decoder.decode(Header.self, from: data) else {
            throw StoreError.invalidData
        }
        guard header.version == Self.version else { throw StoreError.unsupportedVersion(header.version) }
        guard let record = try? decoder.decode(Record.self, from: data) else { throw StoreError.invalidData }
        return record.settings.validated(fallingBackTo: .init())
    }

    public func save(_ settings: PracticeSettings) throws {
        let previous: PracticeSettings
        do {
            previous = try load()
        } catch StoreError.invalidData {
            previous = .init()
        }
        let validated = settings.validated(fallingBackTo: previous)
        let record = Record(version: Self.version, settings: validated)
        let encoder = JSONEncoder()
        encoder.outputFormatting = .sortedKeys
        let data = try encoder.encode(record)
        if data != defaults.data(forKey: Self.key) {
            defaults.set(data, forKey: Self.key)
        }
    }

    public func restoreDefaults() -> PracticeSettings {
        defaults.removeObject(forKey: Self.key)
        return .init()
    }
}
