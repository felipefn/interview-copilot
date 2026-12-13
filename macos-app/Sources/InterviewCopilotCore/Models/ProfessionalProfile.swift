import Foundation

public struct ProfessionalProfile: Codable, Equatable, Sendable {
    public struct Candidate: Codable, Equatable, Sendable {
        public var displayName = ""
        public var headline = ""
    }

    public var version = 1
    public var candidate = Candidate()
    public var records: [ProfileRecord] = []

    public init() {}

    public func duplicate(of record: ProfileRecord) -> ProfileRecord? {
        records.first {
            $0.id != record.id && $0.status != .rejected && $0.kind == record.kind &&
            $0.title.profileKey == record.title.profileKey && $0.details.profileKey == record.details.profileKey &&
            $0.organization.profileKey == record.organization.profileKey && $0.role.profileKey == record.role.profileKey &&
            $0.period.profileKey == record.period.profileKey &&
            $0.skills.map(\.profileKey) == record.skills.map(\.profileKey) &&
            $0.results.map(\.profileKey) == record.results.map(\.profileKey)
        }
    }

    public mutating func update(_ draft: ProfileRecord) {
        guard let index = records.firstIndex(where: { $0.id == draft.id }) else { return }
        var replacement = draft
        if records[index] != draft { replacement.status = .pending }
        records[index] = replacement
    }
}

public struct ProfileRecord: Codable, Equatable, Identifiable, Sendable {
    public enum Kind: String, Codable, CaseIterable, Identifiable, Sendable {
        case experience, personalProject = "personal_project", professionalSkill = "professional_skill", learning, education
        public var id: String { rawValue }
        public var title: String {
            switch self {
            case .experience: "Professional experience"
            case .personalProject: "Personal project"
            case .professionalSkill: "Competency"
            case .learning: "Learning"
            case .education: "Education"
            }
        }
    }

    public enum Status: String, Codable, CaseIterable, Sendable {
        case pending, confirmed, rejected
    }

    public enum Source: String, Codable, Sendable {
        case pdf, text, manual, legacy, legacyResume = "legacy_resume"
        public var title: String {
            switch self {
            case .pdf: "Imported PDF"
            case .text: "Imported text"
            case .manual: "Manual entry"
            case .legacy: "Candidate TOML"
            case .legacyResume: "Résumé reference from Candidate TOML"
            }
        }
    }

    public private(set) var id: String
    public var kind: Kind?
    public var status: Status = .pending
    public var source: Source
    public var title = ""
    public var details = ""
    public var organization = ""
    public var role = ""
    public var period = ""
    public var skills: [String] = []
    public var results: [String] = []
    public var profiles = SessionConfiguration.Profile.allCases.map(\.rawValue)
    public var excerpt = ""
    public var page: Int?
    public var fictional = false

    public init(kind: Kind? = nil, source: Source = .manual) {
        id = UUID().uuidString.lowercased()
        self.kind = kind
        self.source = source
    }

    public func copyForReview() -> Self {
        var copy = self
        copy.id = UUID().uuidString.lowercased()
        copy.status = .pending
        return copy
    }

    public var canConfirm: Bool {
        guard let kind, !title.profileKey.isEmpty, !details.profileKey.isEmpty, !profiles.isEmpty else { return false }
        let knownProfiles = Set(SessionConfiguration.Profile.allCases.map(\.rawValue))
        return Set(profiles).isSubset(of: knownProfiles) &&
            (kind == .experience || (organization.profileKey.isEmpty && role.profileKey.isEmpty)) &&
            (kind == .experience || kind == .personalProject || results.isEmpty) &&
            (skills + results).allSatisfy { !$0.profileKey.isEmpty }
    }
}

extension String {
    fileprivate var profileKey: String {
        split(whereSeparator: \.isWhitespace).joined(separator: " ").lowercased()
    }
}
