import Darwin
import Foundation

// Diagnostics accept only a small, short-lived reply. Discard stderr and keep
// stdout in memory. An inherited pipe must never keep the check waiting.
enum DiagnosticCommand {
    enum Failure: Error { case timeout, invalidOutput }

    @concurrent
    static func run(
        _ executable: URL, _ arguments: [String], in directory: URL, environment: [String: String]? = nil,
        timeout: Duration = .seconds(6)
    ) async throws -> (status: Int32, data: Data) {
        try Task.checkCancellation()
        let pipe = Pipe()
        let reader = pipe.fileHandleForReading
        let fd = reader.fileDescriptor
        guard fcntl(fd, F_SETFL, O_NONBLOCK) != -1 else { throw Failure.invalidOutput }
        let process = Process()
        process.executableURL = executable
        process.arguments = arguments
        process.currentDirectoryURL = directory
        process.environment = environment
        process.standardInput = FileHandle.nullDevice
        process.standardOutput = pipe
        process.standardError = FileHandle.nullDevice
        try process.run()
        defer {
            if process.isRunning {
                let pid = process.processIdentifier
                _ = kill(getpgid(pid) == pid ? -pid : pid, SIGKILL)
            }
        }

        let deadline = ContinuousClock.now + timeout
        var output = Data()
        var buffer = [UInt8](repeating: 0, count: 8192)
        while ContinuousClock.now < deadline {
            try Task.checkCancellation()
            let count = buffer.withUnsafeMutableBytes { Darwin.read(fd, $0.baseAddress, $0.count) }
            if count > 0 {
                guard output.count + count <= 1_048_576 else { throw Failure.invalidOutput }
                output.append(contentsOf: buffer.prefix(count))
                continue
            }
            if count == 0, !process.isRunning { return (process.terminationStatus, output) }
            if count < 0 && errno != EAGAIN && errno != EINTR { throw Failure.invalidOutput }
            try await Task.sleep(for: .milliseconds(25))
        }
        throw Failure.timeout
    }
}
