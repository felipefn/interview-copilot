import Darwin
import Foundation

public enum BackendMessage: Sendable {
    case event(BackendEvent)
    case diagnostic(String)
}

@MainActor
public protocol BackendClient: AnyObject {
    func launch(_ configuration: SessionConfiguration) throws -> AsyncThrowingStream<BackendMessage, any Error>
    func send(_ command: BackendCommand) throws
    /// Wait for a requested shutdown and escalate if the backend fails to exit.
    func shutdown() async
}

@MainActor
public final class BackendProcessClient: BackendClient {
    private let resolve: (SessionConfiguration) throws -> BackendLaunch
    private var process: Process?
    private var input: Pipe?
    private var shutdownTask: Task<Void, Never>?
    private var knownChildren = Set<ProcessIdentity>()
    private var monitor: Task<Void, Never>?
    private var observedExit = false

    public init() { resolve = BackendLaunch.resolve }

    init(resolve: @escaping (SessionConfiguration) throws -> BackendLaunch) { self.resolve = resolve }

    public func launch(_ configuration: SessionConfiguration) throws -> AsyncThrowingStream<BackendMessage, any Error> {
        precondition(process == nil, "Create a new backend client for each session")
        let launch = try resolve(configuration)
        let process = Process()
        let stdin = Pipe()
        let stdout = Pipe()
        let stderr = Pipe()
        let fd = stdin.fileHandleForWriting.fileDescriptor
        guard fcntl(fd, F_SETNOSIGPIPE, 1) != -1 else { throw POSIXError(.EIO) }
        process.executableURL = launch.executable
        process.arguments = launch.arguments
        process.currentDirectoryURL = launch.directory
        process.environment = launch.environment
        process.standardInput = stdin
        process.standardOutput = stdout
        process.standardError = stderr
        let (exit, onExit) = AsyncStream<Int32>.makeStream()
        process.terminationHandler = { process in
            onExit.yield(process.terminationStatus)
            onExit.finish()
        }

        try process.run()
        self.process = process
        input = stdin
        let (output, finishOutput) = Self.chunks(stdout.fileHandleForReading)
        let (errors, finishErrors) = Self.chunks(stderr.fileHandleForReading)
        let (messages, writer) = AsyncThrowingStream<BackendMessage, any Error>.makeStream()
        let diagnosticTask = Task {
            for await chunk in errors {
                let message = String(decoding: chunk, as: UTF8.self).trimmingCharacters(in: .whitespacesAndNewlines)
                if !message.isEmpty { writer.yield(.diagnostic(message)) }
            }
        }
        let tracker = Task { [weak self] in
            while !Task.isCancelled, process.isRunning {
                self?.recordDescendants(of: process)
                try? await Task.sleep(for: .milliseconds(200))
            }
        }

        let cleanup = Task { [weak self] in
            var status: Int32 = -1
            for await value in exit { status = value }
            tracker.cancel()
            self?.observedExit = true
            await self?.reapChildren()
            return status
        }

        // A descendant can inherit the pipes, even if it exits before the tracker sees it.
        // Drain normally first, then bound the wait for EOF after the backend has exited.
        let drain = Task {
            _ = await cleanup.value
            do { try await Task.sleep(for: .seconds(1)) }
            catch { return }
            finishOutput.finish()
            finishErrors.finish()
        }

        monitor = Task { [weak self] in
            defer { drain.cancel() }
            var decoder = BackendEventDecoder()
            var failure: (any Error)?
            var sawStop = false
            for await chunk in output {
                guard failure == nil else { continue } // Drain until the child can exit.
                do {
                    try decoder.receive(chunk) { event in
                        if case .stopped = event.payload { sawStop = true }
                        writer.yield(.event(event))
                    }
                } catch {
                    failure = error
                    writer.finish(throwing: error)
                }
            }
            if failure == nil, let self,
               !(await self.waitForExit(.milliseconds(500), process: process)) {
                if !sawStop { writer.finish(throwing: BackendLaunchError.outputClosed) }
                try? stdin.fileHandleForWriting.close()
                Task { await self.shutdown() }
            }
            let status = await cleanup.value
            await diagnosticTask.value
            try? stdin.fileHandleForWriting.close()
            do {
                try decoder.finish()
                if status != 0 { throw BackendLaunchError.exited(status) }
                writer.finish()
            } catch {
                writer.finish(throwing: error)
            }
        }
        return messages
    }

    public func send(_ command: BackendCommand) throws {
        guard let process, process.isRunning, let input else { throw BackendLaunchError.commandUnavailable }
        try input.fileHandleForWriting.write(contentsOf: command.line())
    }

    public func shutdown() async {
        if let shutdownTask { return await shutdownTask.value }
        let task = Task {
            guard let process else { return }
            recordDescendants(of: process)
            if !(await waitForExit(.seconds(6), process: process)) {
                process.interrupt()
                if !(await waitForExit(.seconds(8), process: process)) {
                    recordDescendants(of: process)
                    process.terminate()
                    if !(await waitForExit(.seconds(2), process: process)), process.isRunning {
                        _ = kill(process.processIdentifier, SIGKILL)
                    }
                }
            }
            await monitor?.value
        }
        shutdownTask = task
        await task.value
        shutdownTask = nil
    }

    private func waitForExit(_ duration: Duration, process: Process) async -> Bool {
        let deadline = ContinuousClock.now + duration
        while !observedExit, process.isRunning, ContinuousClock.now < deadline {
            try? await Task.sleep(for: .milliseconds(50))
        }
        return observedExit || !process.isRunning
    }

    private func recordDescendants(of process: Process) {
        guard process.isRunning else { return }
        knownChildren = knownChildren.filter { $0.alive }
        var parents = [process.processIdentifier]
        var visited = Set(parents)
        while let parent = parents.popLast() {
            var children = [pid_t](repeating: 0, count: 64)
            let result = children.withUnsafeMutableBytes { proc_listchildpids(parent, $0.baseAddress, Int32($0.count)) }
            guard result > 0 else { continue }
            for pid in children where pid > 0 && visited.insert(pid).inserted {
                if let identity = ProcessIdentity(pid) { knownChildren.insert(identity) }
                parents.append(pid)
            }
        }
    }

    private func reapChildren() async {
        let children = knownChildren.filter { $0.alive }
        guard !children.isEmpty else { return }
        for child in children where child.alive { _ = kill(child.pid, SIGTERM) }
        let deadline = ContinuousClock.now + .seconds(2)
        while children.contains(where: { $0.alive }), ContinuousClock.now < deadline {
            try? await Task.sleep(for: .milliseconds(50))
        }
        for child in children where child.alive { _ = kill(child.pid, SIGKILL) }
    }

    private static func chunks(_ handle: FileHandle) -> (AsyncStream<Data>, AsyncStream<Data>.Continuation) {
        let (stream, continuation) = AsyncStream<Data>.makeStream()
        handle.readabilityHandler = { handle in
            let data = handle.availableData
            if data.isEmpty {
                handle.readabilityHandler = nil
                continuation.finish()
            } else {
                continuation.yield(data)
            }
        }
        continuation.onTermination = { _ in handle.readabilityHandler = nil }
        return (stream, continuation)
    }
}

private struct ProcessIdentity: Hashable {
    let pid: pid_t
    let seconds: UInt64
    let microseconds: UInt64

    init?(_ pid: pid_t) {
        var info = proc_bsdinfo()
        let size = Int32(MemoryLayout<proc_bsdinfo>.size)
        guard proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info, size) == size else { return nil }
        self.pid = pid
        seconds = info.pbi_start_tvsec
        microseconds = info.pbi_start_tvusec
    }

    var alive: Bool { Self(pid) == self }
}
