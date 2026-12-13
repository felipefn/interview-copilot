import Darwin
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
    private let directory: URL
    public nonisolated let file: URL

    public init(directory: URL = URL.applicationSupportDirectory.appending(path: "local.interviewcopilot.practice/ProfessionalProfile")) {
        self.directory = directory
        file = directory.appending(path: Self.name)
    }

    static func usesManagedFormat(_ url: URL?) -> Bool {
        url?.lastPathComponent.hasSuffix(".interview-profile.json") == true
    }

    public func load() throws -> ProfessionalProfile? {
        let fd = try openDirectory(create: false)
        guard fd >= 0 else { return nil }
        defer { close(fd) }
        return try read(in: fd)
    }

    public func save(_ profile: ProfessionalProfile, replacing previous: ProfessionalProfile?) throws {
        try Self.validate(profile)
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        encoder.outputFormatting = [.sortedKeys, .prettyPrinted]
        let bytes = try encoder.encode(profile)
        guard bytes.count <= Self.maximumBytes else { throw Failure.invalidProfile }

        let directoryFD = try openDirectory(create: true)
        defer { close(directoryFD) }
        guard flock(directoryFD, LOCK_EX | LOCK_NB) == 0 else { throw Failure.changed }
        guard try read(in: directoryFD) == previous else { throw Failure.changed }

        let name = ".profile-\(UUID().uuidString)"
        let fd = openat(directoryFD, name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0 else { throw Failure.unavailable }
        defer { unlinkat(directoryFD, name, 0) }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        guard fchmod(fd, 0o600) == 0 else { throw Failure.unavailable }
        try handle.write(contentsOf: bytes)
        try handle.synchronize()
        try handle.close()
        guard renameat(directoryFD, name, directoryFD, Self.name) == 0 else { throw Failure.unavailable }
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

    private func openDirectory(create: Bool) throws -> Int32 {
        if create {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true,
                                                    attributes: [.posixPermissions: 0o700])
        }
        let fd = open(directory.path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC)
        if fd < 0, !create, errno == ENOENT { return -1 }
        guard fd >= 0 else { throw Failure.unavailable }
        var attributes = stat()
        guard fstat(fd, &attributes) == 0, attributes.st_uid == geteuid(), fchmod(fd, 0o700) == 0 else {
            close(fd)
            throw Failure.unavailable
        }
        if create {
            var folder = directory
            var values = URLResourceValues()
            values.isExcludedFromBackup = true
            try? folder.setResourceValues(values)
        }
        return fd
    }

    private func read(in directoryFD: Int32) throws -> ProfessionalProfile? {
        let fd = openat(directoryFD, Self.name, O_RDONLY | O_NOFOLLOW | O_NONBLOCK | O_CLOEXEC)
        if fd < 0, errno == ENOENT { return nil }
        guard fd >= 0 else { throw Failure.unavailable }
        let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        defer { try? handle.close() }
        var attributes = stat()
        guard fstat(fd, &attributes) == 0, attributes.st_uid == geteuid(), attributes.st_nlink == 1,
              attributes.st_mode & S_IFMT == S_IFREG, fchmod(fd, 0o600) == 0 else {
            throw Failure.unavailable
        }
        guard let data = try handle.read(upToCount: Self.maximumBytes + 1) else { throw Failure.invalidProfile }
        return try Self.decode(data)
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
