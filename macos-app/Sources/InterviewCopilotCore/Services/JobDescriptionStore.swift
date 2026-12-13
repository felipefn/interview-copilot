import Foundation

public struct JobDescription: Codable, Equatable, Sendable {
    public private(set) var version = 1
    public var title: String
    public var company: String
    public var description: String

    public init(title: String = "", company: String = "", description: String = "") {
        self.title = title
        self.company = company
        self.description = description
    }

    public var isValid: Bool {
        version == 1 && !description.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty &&
            description.utf8.count <= 512 * 1024 && title.utf8.count <= 512 && company.utf8.count <= 512
    }
}

public actor JobDescriptionStore {
    public enum Failure: LocalizedError {
        case unavailable, invalid, changed

        public var errorDescription: String? {
            switch self {
            case .unavailable: "The job description file could not be read or saved. Check access and select it again."
            case .invalid: "Use a nonempty UTF-8 description up to 512 KiB. Title and company are optional and each can use up to 512 bytes."
            case .changed: "The saved job changed in another window. Reopen the job editor before saving."
            }
        }
    }

    private let document: PrivateDocumentFile
    public nonisolated let file: URL

    public init(directory: URL = URL.applicationSupportDirectory.appending(path: "local.interviewcopilot.practice/JobDescription")) {
        document = PrivateDocumentFile(directory: directory, name: "vacancy.interview-job.json", maximumBytes: 4 * 1024 * 1024)
        file = document.url
    }

    static func usesManagedFormat(_ url: URL?) -> Bool {
        url?.lastPathComponent.hasSuffix(".interview-job.json") == true
    }

    public func load() throws -> JobDescription? {
        do { return try document.load().map(Self.decode) }
        catch PrivateDocumentFile.Failure.invalidSize { throw Failure.invalid }
        catch is PrivateDocumentFile.Failure { throw Failure.unavailable }
    }

    public func save(_ job: JobDescription, replacing previous: JobDescription?) throws {
        guard job.isValid else { throw Failure.invalid }
        try replace(try JSONEncoder().encode(job), previous: previous)
    }

    public func remove(replacing previous: JobDescription?) throws {
        try replace(nil, previous: previous)
    }

    private func replace(_ data: Data?, previous: JobDescription?) throws {
        do {
            try document.replace(with: data) { try $0.map(Self.decode) == previous }
        } catch PrivateDocumentFile.Failure.changed { throw Failure.changed }
        catch PrivateDocumentFile.Failure.invalidSize { throw Failure.invalid }
        catch is PrivateDocumentFile.Failure { throw Failure.unavailable }
    }

    @concurrent public static func readSelectedFile(_ url: URL) async throws -> JobDescription {
        let scope = url.startAccessingSecurityScopedResource()
        defer { if scope { url.stopAccessingSecurityScopedResource() } }
        guard url.isReadableLocalFile else { throw Failure.unavailable }
        let handle = try FileHandle(forReadingFrom: url)
        defer { try? handle.close() }
        let managed = usesManagedFormat(url)
        let limit = managed ? 4 * 1024 * 1024 : 512 * 1024
        let bytes = try handle.read(upToCount: limit + 1) ?? Data()
        guard bytes.count <= limit else { throw Failure.invalid }
        if managed { return try decode(bytes) }
        let bom: [UInt8] = [0xef, 0xbb, 0xbf]
        let textBytes = bytes.starts(with: bom) ? bytes.dropFirst(bom.count) : bytes
        guard let description = String(data: textBytes, encoding: .utf8) else { throw Failure.invalid }
        let job = JobDescription(description: description)
        guard job.isValid else { throw Failure.invalid }
        return job
    }

    private static func decode(_ data: Data) throws -> JobDescription {
        guard let job = try? JSONDecoder().decode(JobDescription.self, from: data), job.isValid else {
            throw Failure.invalid
        }
        return job
    }
}
