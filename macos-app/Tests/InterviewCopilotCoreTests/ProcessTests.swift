import Darwin
import Foundation
import Testing
@testable import InterviewCopilotCore

@Test @MainActor func processesCommandsAndKeepsStderrSeparate() async throws {
    let client = BackendProcessClient { _ in
        BackendLaunch(executable: URL(fileURLWithPath: "/bin/sh"), arguments: ["-c", """
            printf '%s' '{"version":1,"type":"session.ready",'
            sleep 0.05
            printf '%s\\n' '"session_id":"s","seq":1,"payload":{}}'
            printf 'diagnostic on stderr\\n' >&2
            IFS= read -r command
            case "$command" in
                *session.stop*) printf '%s\\n' '{"version":1,"type":"session.stopped","session_id":"s","seq":2,"payload":{"reason":"requested"}}' ;;
                *) exit 5 ;;
            esac
            """],
            directory: URL(fileURLWithPath: "/tmp"), environment: ProcessInfo.processInfo.environment)
    }

    var sequence = [Int]()
    var diagnostics = [String]()
    for try await message in try client.launch(SessionConfiguration()) {
        switch message {
        case .event(let event):
            sequence.append(event.seq)
            if case .ready = event.payload { try client.send(BackendCommand(.stop)) }
        case .diagnostic(let text):
            diagnostics.append(text)
        }
    }
    await client.shutdown()
    #expect(sequence == [1, 2])
    #expect(diagnostics.joined().contains("diagnostic on stderr"))
}

@Test @MainActor func handlesUnexpectedExitAndReapsKnownChild() async throws {
    let client = BackendProcessClient { _ in
        BackendLaunch(executable: URL(fileURLWithPath: "/bin/sh"), arguments: ["-c", """
            sleep 30 & printf '%s\\n' "$!" >&2
            sleep 1
            exit 7
            """], directory: URL(fileURLWithPath: "/tmp"), environment: ProcessInfo.processInfo.environment)
    }

    var child: Int32?
    do {
        for try await message in try client.launch(SessionConfiguration()) {
            if case .diagnostic(let text) = message {
                child = Int32(text.trimmingCharacters(in: .whitespacesAndNewlines))
            }
        }
        Issue.record("Expected a process exit error")
    } catch BackendLaunchError.exited(let status) {
        #expect(status == 7)
    }
    await client.shutdown()
    let pid = try #require(child)
    try await waitUntil("orphaned child removed") { kill(pid, 0) == -1 && errno == ESRCH }
}

@Test @MainActor func closedEventPipeReportsFailureBeforeTheBackendExits() async throws {
    let client = BackendProcessClient { _ in
        BackendLaunch(executable: URL(fileURLWithPath: "/bin/sh"), arguments: ["-c", """
            printf '%s\n' '{"version":1,"type":"session.ready","session_id":"s","seq":1,"payload":{}}'
            exec 1>&-
            IFS= read -r command
            """], directory: URL(fileURLWithPath: "/tmp"), environment: ProcessInfo.processInfo.environment)
    }

    await #expect(throws: BackendLaunchError.outputClosed) {
        for try await _ in try client.launch(SessionConfiguration()) {}
    }
    await client.shutdown()
}

@Test func lookupDoesNotDependOnPATH() throws {
    let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent().deletingLastPathComponent()
        .deletingLastPathComponent().deletingLastPathComponent()
    let settings = try BackendLaunch.project(nil, home: URL(fileURLWithPath: "/nonexistent"),
                                             bundle: root.appending(path: "macos-app/.build/Test.app"))
    #expect(settings.path == root.path)
}

@Test @MainActor func openAICredentialOnlyTravelsThroughPrivateInputBeforeJSONLines() async throws {
    var configuration = SessionConfiguration()
    configuration.provider = .openAI
    let client = BackendProcessClient(readOpenAIKey: { "fixture-key" }) { _ in
        BackendLaunch(executable: URL(fileURLWithPath: "/bin/sh"), arguments: ["-c", """
            [ -z "${OPENAI_API_KEY:-}" ] || exit 4
            IFS= read -r credential
            case "$credential" in
                fixture-*) ;;
                *) exit 5 ;;
            esac
            printf '%s\\n' '{"version":1,"type":"session.ready","session_id":"fixture","seq":1,"payload":{}}'
            IFS= read -r command
            case "$command" in
                *session.stop*) printf '%s\\n' '{"version":1,"type":"session.stopped","session_id":"fixture","seq":2,"payload":{"reason":"requested"}}' ;;
                *) exit 6 ;;
            esac
            """], directory: URL(fileURLWithPath: "/tmp"), environment: [:])
    }

    var sequence: [Int] = []
    for try await message in try client.launch(configuration) {
        switch message {
        case .event(let event):
            sequence.append(event.seq)
            if case .ready = event.payload { try client.send(BackendCommand(.stop)) }
        case .diagnostic:
            Issue.record("The credential bootstrap should have no diagnostic output")
        }
    }
    await client.shutdown()
    #expect(sequence == [1, 2])

    let missing = BackendProcessClient(readOpenAIKey: { nil }) { _ in
        BackendLaunch(executable: URL(fileURLWithPath: "/nonexistent"), arguments: [],
                      directory: URL(fileURLWithPath: "/tmp"), environment: [:])
    }
    #expect(throws: BackendLaunchError.missingOpenAIKey) { try missing.launch(configuration) }
}
