import Foundation

public actor ProfessionalProfileStore {
    public enum Failure: LocalizedError {
        case unavailable, invalidProfile, changed, legacyUnreadable

        public var errorDescription: String? {
            switch self {
            case .unavailable: "The private profile folder could not be accessed. Check its permissions and try again."
            case .invalidProfile: "The profile is invalid or exceeds 1 MiB. Check the records before saving."
            case .changed: "The saved profile changed in another window. Reopen the editor before saving."
            case .legacyUnreadable: "Could not read the selected Candidate TOML. Check the file, résumé references, and local Python setup."
            }
        }
    }

    private static let name = "candidate.interview-profile.json"
    private static let maximumBytes = 1_048_576
    private let document: PrivateDocumentFile
    public nonisolated let file: URL

    public init(directory: URL = URL.applicationSupportDirectory.appending(path: "local.interviewcopilot.practice/ProfessionalProfile")) {
        document = PrivateDocumentFile(directory: directory, name: Self.name, maximumBytes: Self.maximumBytes)
        file = document.url
    }

    static func usesManagedFormat(_ url: URL?) -> Bool {
        url?.lastPathComponent.hasSuffix(".interview-profile.json") == true
    }

    public func load() throws -> ProfessionalProfile? {
        do { return try document.load().map(Self.decode) }
        catch PrivateDocumentFile.Failure.invalidSize { throw Failure.invalidProfile }
        catch is PrivateDocumentFile.Failure { throw Failure.unavailable }
    }

    public func save(_ profile: ProfessionalProfile, replacing previous: ProfessionalProfile?) throws {
        try Self.validate(profile)
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        encoder.outputFormatting = [.sortedKeys, .prettyPrinted]
        let bytes = try encoder.encode(profile)
        do {
            try document.replace(with: bytes) { try $0.map(Self.decode) == previous }
        } catch PrivateDocumentFile.Failure.changed { throw Failure.changed }
        catch PrivateDocumentFile.Failure.invalidSize { throw Failure.invalidProfile }
        catch is PrivateDocumentFile.Failure { throw Failure.unavailable }
    }

    @concurrent public static func copyLegacy(_ candidate: URL, configuration: SessionConfiguration) async throws -> ProfessionalProfile {
        guard candidate.isReadableLocalFile else { throw Failure.legacyUnreadable }
        let scope = candidate.startAccessingSecurityScopedResource()
        defer { if scope { candidate.stopAccessingSecurityScopedResource() } }
        let home = FileManager.default.homeDirectoryForCurrentUser
        let project = try BackendLaunch.project(configuration.project, home: home, bundle: Bundle.main.bundleURL)
        let launcher = try BackendLaunch.launcher(configuration.launcher, in: project)
        do {
            let result = try await DiagnosticCommand.run(launcher.executable,
                launcher.arguments + ["profile-editor-read", candidate.path], in: project)
            guard result.status == 0 else { throw Failure.legacyUnreadable }
            return try decode(result.data)
        } catch is CancellationError {
            throw CancellationError()
        } catch {
            throw Failure.legacyUnreadable
        }
    }

    private static func decode(_ data: Data) throws -> ProfessionalProfile {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        guard data.count <= maximumBytes, let profile = try? decoder.decode(ProfessionalProfile.self, from: data) else {
            throw Failure.invalidProfile
        }
        try validate(profile)
        return profile
    }

    private static func validate(_ profile: ProfessionalProfile) throws {
        guard profile.version == 1, Set(profile.records.map(\.id)).count == profile.records.count,
              profile.records.allSatisfy({ $0.status != .confirmed || $0.canConfirm }) else {
            throw Failure.invalidProfile
        }
    }
}
