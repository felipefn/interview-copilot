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
        records.first { Self.isDuplicate($0, of: record) }
    }

    /// Pending records that could be confirmed one by one, leaving later copies of an earlier record pending.
    public var readyToConfirm: [ProfileRecord.ID] {
        records.indices.filter { index in
            let record = records[index]
            return record.status == .pending && record.canConfirm
                && !records[..<index].contains { Self.isDuplicate($0, of: record) }
        }.map { records[$0].id }
    }

    /// Confirms the selected records that are ready; incomplete ones and later duplicates stay pending.
    public mutating func confirm(_ selection: Set<ProfileRecord.ID>) {
        let ready = Set(readyToConfirm).intersection(selection)
        for index in records.indices where ready.contains(records[index].id) { records[index].status = .confirmed }
    }

    private static func isDuplicate(_ other: ProfileRecord, of record: ProfileRecord) -> Bool {
        other.id != record.id && other.status != .rejected && other.kind == record.kind &&
            other.title.profileKey == record.title.profileKey && other.details.profileKey == record.details.profileKey &&
            other.organization.profileKey == record.organization.profileKey && other.role.profileKey == record.role.profileKey &&
            other.period.profileKey == record.period.profileKey &&
            other.skills.map(\.profileKey) == record.skills.map(\.profileKey) &&
            other.results.map(\.profileKey) == record.results.map(\.profileKey)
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
        case personalAnswer = "personal_answer"
        public var id: String { rawValue }
        public var title: String {
            switch self {
            case .experience: "Professional experience"
            case .personalProject: "Personal project"
            case .professionalSkill: "Competency"
            case .learning: "Learning"
            case .education: "Education"
            case .personalAnswer: "Personal answers"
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
