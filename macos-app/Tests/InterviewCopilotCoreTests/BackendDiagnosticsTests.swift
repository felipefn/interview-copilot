import Foundation
import Testing
@testable import InterviewCopilotCore

@MainActor
private struct TemporaryBackend {
    let project = FileManager.default.temporaryDirectory.appending(path: "ic-backend-\(UUID())")

    func configuration() throws -> SessionConfiguration {
        let files = FileManager.default
        let capture = project.appending(path: "swift-capture/.build/debug/swift-capture")
        let launcher = project.appending(path: ".venv/bin/python")
        for directory in [project.appending(path: "knowledge/profiles"), capture.deletingLastPathComponent(),
                          launcher.deletingLastPathComponent()] {
            try files.createDirectory(at: directory, withIntermediateDirectories: true)
        }
        for path in ["pyproject.toml", "swift-capture/Package.swift"] {
            try Data().write(to: project.appending(path: path))
        }
        for executable in [capture, launcher] {
            try Data("#!/bin/sh\nexit 1\n".utf8).write(to: executable)
            try files.setAttributes([.posixPermissions: 0o700], ofItemAtPath: executable.path)
        }
        var configuration = SessionConfiguration()
        configuration.project = project
        configuration.launcher = launcher
        return configuration
    }

    func remove() { try? FileManager.default.removeItem(at: project) }
}

@Test @MainActor func backendLaunchUsesSavedNormalizationAndSilenceInterval() throws {
    let fixture = TemporaryBackend()
    defer { fixture.remove() }
    var configuration = try fixture.configuration()
    configuration.normalizeTechnicalTerms = false
    configuration.questionSilenceMS = 1_234.5
    configuration.autoQuestion = true
    configuration.audioSourceId = "app:org.example.player"
    configuration.rag = false
    let launch = try BackendLaunch.resolve(configuration)
    let flag = try #require(launch.arguments.firstIndex(of: "--question-silence-ms"))
    #expect(launch.arguments[flag + 1] == "1234.5")
    #expect(launch.arguments.contains("--no-normalization"))
    #expect(launch.arguments.contains("--auto-question"))
    #expect(launch.arguments.contains("--no-rag"))
    #expect(launch.arguments.contains("app:org.example.player"))

    configuration.questionSilenceMS = 0
    #expect(throws: BackendLaunchError.invalidSilenceInterval) { try BackendLaunch.resolve(configuration) }
    configuration.questionSilenceMS = 850
    configuration.candidate = fixture.project.appending(path: "missing.toml")
    #expect(throws: BackendLaunchError.unreadableCandidate) { try BackendLaunch.resolve(configuration) }
}

@Test @MainActor func checkUsesSelectedAPIAndDistinguishesModelAvailability() async throws {
    let fixture = TemporaryBackend()
    defer { fixture.remove() }
    var configuration = try fixture.configuration()
    let model = configuration.model.rawValue
    let loaded = await BackendDiagnostics.check(configuration) { request in
        #expect(request.url?.path == "/api/v1/models")
        #expect(request.httpMethod == "GET")
        return try reply(to: request, body: """
            {"models":[{"key":"\(model)","loaded_instances":[{"id":"instance-1"}]}]}
            """)
    }
    #expect(loaded == .modelLoaded)
    let downloaded = await BackendDiagnostics.check(configuration) { request in
        try reply(to: request, body: """
            {"models":[{"key":"\(model)","loaded_instances":[]}]}
            """)
    }
    #expect(downloaded == .modelUnloaded)
    configuration.api = .openai
    let compatible = await BackendDiagnostics.check(configuration) { request in
        #expect(request.url?.path == "/v1/models")
        return try reply(to: request, body: """
            {"data":[{"id":"\(model)"}]}
            """)
    }
    #expect(compatible == .modelAvailable)
    let missing = await BackendDiagnostics.check(configuration) { try reply(to: $0, body: #"{"data":[]}"#) }
    #expect(missing == .modelMissing)
}

@Test @MainActor func checkReportsFailuresWithoutReturningServerText() async throws {
    let fixture = TemporaryBackend()
    defer { fixture.remove() }
    var configuration = try fixture.configuration()
    let rejected = await BackendDiagnostics.check(configuration) {
        try reply(to: $0, status: 401, body: "private-message")
    }
    #expect(rejected == .authenticationRequired)
    let malformed = await BackendDiagnostics.check(configuration) { try reply(to: $0, body: "private-message") }
    #expect(malformed == .unexpectedResponse)
    let notFound = await BackendDiagnostics.check(configuration) { try reply(to: $0, status: 404, body: "private-message") }
    #expect(notFound == .httpError(404))
    let offline = await BackendDiagnostics.check(configuration) { _ in throw URLError(.cannotConnectToHost) }
    #expect(offline == .unreachable)

    configuration.launcher = fixture.project
    let invalid = await BackendDiagnostics.check(configuration) { request in
        Issue.record("Invalid configuration made an HTTP request")
        return try reply(to: request)
    }
    #expect(invalid == .configurationIssue(BackendLaunchError.missingLauncher.localizedDescription))
}

@Test @MainActor func staleBackendCheckIsNotShownAfterSettingsChange() async throws {
    let (results, reply) = AsyncStream<BackendDiagnostic>.makeStream()
    let viewModel = SessionViewModel(factory: { _ in DemoBackendClient() }, discoverAudio: { _ in [] },
                                     diagnoseBackend: { _ in
        for await result in results { return result }
        return .unreachable
    })
    let check = Task { await viewModel.checkBackend() }
    defer {
        reply.finish()
        check.cancel()
    }
    try await waitUntil("diagnostic in progress") { viewModel.isCheckingBackend }
    viewModel.configuration.model = .qwen27B
    reply.yield(.modelLoaded)
    await check.value
    #expect(viewModel.backendCheck == nil)
    #expect(!viewModel.isCheckingBackend)
}

private func reply(to request: URLRequest, status: Int = 200, body: String = "") throws -> (Data, URLResponse) {
    let url = try #require(request.url)
    let response = try #require(HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil))
    return (Data(body.utf8), response)
}
