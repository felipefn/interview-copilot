import Foundation

public struct AudioSourceOption: Codable, Identifiable, Sendable {
    public struct Member: Codable, Sendable {
        public let pid: Int
        public let audioObjectId: UInt32
        public let name: String
        public let bundleId: String?
        public let isRunningOutput: Bool
    }

    public let id: String
    public let name: String
    public let bundleId: String?
    public var processes: [Member]? = nil
}

enum AudioDiscoveryError: LocalizedError {
    case commandFailed(Int32)
    case invalidResponse

    var errorDescription: String? {
        switch self {
        case .commandFailed(77):
            "Audio access was denied. Check Screen & System Audio Recording in System Settings."
        case .commandFailed:
            "Core Audio source discovery failed. Check audio access and rebuild swift-capture if needed."
        case .invalidResponse:
            "The capture CLI returned an invalid source list. Rebuild swift-capture."
        }
    }
}

@MainActor
enum AudioSourceCatalog {
    static func discover(project: URL?) async throws -> [AudioSourceOption] {
        let home = FileManager.default.homeDirectoryForCurrentUser
        let root = try BackendLaunch.project(project, home: home, bundle: Bundle.main.bundleURL)
        let process = Process()
        let pipe = Pipe()
        process.executableURL = try BackendLaunch.captureBinary(in: root)
        process.arguments = ["list-audio-sources", "--json"]
        process.currentDirectoryURL = root
        process.environment = ProcessInfo.processInfo.environment.filter { !["OPENAI_API_KEY", "ANTHROPIC_API_KEY"].contains($0.key) }
        process.standardOutput = pipe
        process.standardError = FileHandle.nullDevice
        let (exit, notify) = AsyncStream<Int32>.makeStream()
        process.terminationHandler = { process in
            notify.yield(process.terminationStatus)
            notify.finish()
        }

        try process.run()
        let reader = Task.detached { pipe.fileHandleForReading.readDataToEndOfFile() }
        let timeout = Task {
            try? await Task.sleep(for: .seconds(6))
            if !Task.isCancelled && process.isRunning { process.terminate() }
        }
        defer { timeout.cancel() }
        return try await withTaskCancellationHandler {
            let data = await reader.value
            for await status in exit {
                if status != 0 { throw AudioDiscoveryError.commandFailed(status) }
            }
            try Task.checkCancellation()
            return try decode(data)
        } onCancel: {
            if process.isRunning { process.terminate() }
        }
    }

    static func decode(_ data: Data) throws -> [AudioSourceOption] {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        guard let sources = try? decoder.decode([AudioSourceOption].self, from: data),
              sources.allSatisfy({ !$0.id.isEmpty && $0.id != "system" && !$0.name.isEmpty }),
              Set(sources.map(\.id)).count == sources.count else {
            throw AudioDiscoveryError.invalidResponse
        }
        return sources
    }
}
