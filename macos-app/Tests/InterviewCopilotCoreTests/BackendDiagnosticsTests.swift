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
    configuration.endpoint = "http://localhost:3456/api/v1"
    let launch = try BackendLaunch.resolve(configuration)
    #expect(launch.environment["IC_GENERATION_PROVIDER"] == configuration.provider.rawValue)
    #expect(launch.environment["IC_GENERATION_MODEL"] == configuration.model.rawValue)
    #expect(launch.environment["IC_GENERATION_BASE_URL"] == configuration.endpoint)
    #expect(launch.environment["IC_LMSTUDIO_BASE_URL"] == configuration.endpoint)
    #expect(launch.environment["IC_LMSTUDIO_BACKEND"] == configuration.api.rawValue)
    let flag = try #require(launch.arguments.firstIndex(of: "--question-silence-ms"))
    #expect(launch.arguments[flag + 1] == "1234.5")
    #expect(launch.arguments.contains("--no-normalization"))
    #expect(launch.arguments.contains("--auto-question"))
    #expect(launch.arguments.contains("--no-rag"))
    #expect(!launch.arguments.contains("--inspect-answers"))
    configuration.inspectAnswers = true
    #expect(try BackendLaunch.resolve(configuration).arguments.contains("--inspect-answers"))
    #expect(!launch.arguments.contains("--english-level"))
    configuration.englishLevel = .b1
    configuration.technicalDepth = .advanced
    let languageArguments = try BackendLaunch.resolve(configuration).arguments
    let level = try #require(languageArguments.firstIndex(of: "--english-level"))
    let depth = try #require(languageArguments.firstIndex(of: "--technical-depth"))
    #expect(languageArguments.dropFirst(level + 1).first == "B1")
    #expect(languageArguments.dropFirst(depth + 1).first == "advanced")
    #expect(launch.arguments.contains("app:org.example.player"))

    configuration.questionSilenceMS = 0
    #expect(throws: BackendLaunchError.invalidSilenceInterval) { try BackendLaunch.resolve(configuration) }
    configuration.questionSilenceMS = 850
    configuration.candidate = fixture.project.appending(path: "missing.toml")
    #expect(throws: BackendLaunchError.unreadableCandidate) { try BackendLaunch.resolve(configuration) }
}

private extension BackendDiagnostic {
    subscript(_ component: Check.Component) -> Check? { checks.first { $0.id == component } }
}

private func pythonResult(
    strategy: String = "bm25", embedding: String? = nil, candidate: String? = nil, job: String? = nil
) throws -> Data {
    var values = ["strategy": strategy, "project": "valid"]
    values["embedding_model"] = embedding
    values["candidate"] = candidate
    values["job"] = job
    return try JSONEncoder().encode(values)
}

private let localProbe: BackendDiagnostics.Command = { executable, arguments, _, environment in
    if executable.lastPathComponent == "swift-capture" {
        #expect(arguments == ["check-audio-source", "system"])
        return (0, Data())
    }
    #expect(arguments.contains("check-backend"))
    #expect(environment?["UV_OFFLINE"] == "1")
    #expect(environment?["IC_GENERATION_PROVIDER"] == "lm-studio")
    #expect(environment?["IC_GENERATION_MODEL"] == environment?["IC_LMSTUDIO_MODEL"])
    #expect(environment?["IC_GENERATION_BASE_URL"] == environment?["IC_LMSTUDIO_BASE_URL"])
    return (0, try pythonResult())
}

@Test @MainActor func checkUsesSelectedAPIAndDistinguishesModelAvailability() async throws {
    let fixture = TemporaryBackend()
    defer { fixture.remove() }
    var configuration = try fixture.configuration()
    let model = configuration.model.rawValue
    let loaded = await BackendDiagnostics.check(configuration, load: { request in
        #expect(request.url?.path == "/api/v1/models")
        #expect(request.httpMethod == "GET")
        #expect(request.httpBody == nil)
        return try reply(to: request, body: """
            {"models":[{"key":"\(model)","type":"llm","loaded_instances":[{"id":"instance-1"}]}]}
            """)
    }, command: localProbe)
    #expect(loaded[.generation]?.status == .passed)
    #expect(loaded[.generation]?.message.contains("loaded") == true)
    #expect(loaded[.generation]?.message.contains("was not tested") == true)
    #expect(loaded[.launcher]?.status == .passed)
    #expect(loaded[.capture]?.status == .passed)
    #expect(loaded[.audio]?.message.contains("permission was not tested") == true)
    let downloaded = await BackendDiagnostics.check(configuration, load: { request in
        try reply(to: request, body: """
            {"models":[{"key":"\(model)","type":"llm","loaded_instances":[]}]}
            """)
    }, command: localProbe)
    #expect(downloaded[.generation]?.status == .warning)
    configuration.api = .openai
    let compatible = await BackendDiagnostics.check(configuration, load: { request in
        #expect(request.url?.path == "/v1/models")
        return try reply(to: request, body: """
            {"data":[{"id":"\(model)"}]}
            """)
    }, command: localProbe)
    #expect(compatible[.generation]?.status == .passed)
    #expect(compatible[.generation]?.message.contains("catalog lists") == true)
    let missing = await BackendDiagnostics.check(configuration, load: {
        try reply(to: $0, body: #"{"data":[]}"#)
    }, command: localProbe)
    #expect(missing[.generation]?.status == .failed)
    #expect(missing[.server]?.status == .passed)
}

@Test @MainActor func checkReportsFailuresWithoutReturningServerText() async throws {
    let fixture = TemporaryBackend()
    defer { fixture.remove() }
    let configuration = try fixture.configuration()
    let marker = "FICTITIOUS_PRIVATE_API_KEY_OR_BODY"
    for status in [401, 403, 404, 200] {
        let diagnostic = await BackendDiagnostics.check(configuration, load: {
            try reply(to: $0, status: status, body: marker)
        }, command: localProbe)
        #expect(diagnostic[.server]?.status == .failed)
        #expect(diagnostic[.generation]?.status == .notChecked)
        #expect(diagnostic.checks.allSatisfy { !$0.message.contains(marker) })
        if status == 401 || status == 403 {
            #expect(diagnostic[.server]?.message.contains("IC_LMSTUDIO_API_KEY") == true)
        }
    }
    let offline = await BackendDiagnostics.check(configuration, load: { _ in
        throw URLError(.cannotConnectToHost, userInfo: [NSLocalizedDescriptionKey: marker])
    }, command: localProbe)
    #expect(offline[.server]?.message.contains("Start its local server") == true)
    #expect(offline.checks.allSatisfy { !$0.message.contains(marker) })
}

@Test @MainActor func diagnosticsReportIndependentPathFailuresWithoutSendingDataOffDevice() async throws {
    let fixture = TemporaryBackend()
    defer { fixture.remove() }
    var configuration = try fixture.configuration()
    let marker = "FICTITIOUS_PRIVATE_PATH"
    configuration.project = fixture.project.appending(path: marker)
    configuration.launcher = fixture.project
    configuration.candidate = fixture.project.appending(path: marker + ".toml")
    configuration.jobDescription = fixture.project.appending(path: marker + ".md")
    configuration.endpoint = "http://example.invalid/v1"
    let invalid = await BackendDiagnostics.check(configuration, load: { _ in
        Issue.record("Invalid endpoint made an HTTP request")
        throw URLError(.badURL)
    }, command: { _, _, _, _ in
        Issue.record("Invalid project started a command")
        throw URLError(.badURL)
    })
    for component: BackendDiagnostic.Check.Component in [.project, .launcher, .server, .candidate, .job] {
        #expect(invalid[component]?.status == .failed)
    }
    #expect(invalid[.capture]?.status == .notChecked)
    #expect(invalid[.audio]?.status == .notChecked)
    #expect(invalid[.embeddings]?.requirement == .undetermined)
    #expect(invalid.checks.allSatisfy { !$0.message.contains(marker) })

    configuration.project = fixture.project
    configuration.launcher = fixture.project.appending(path: ".venv/bin/python")
    try FileManager.default.removeItem(at: fixture.project.appending(path: "swift-capture/.build/debug/swift-capture"))
    let missingCapture = await BackendDiagnostics.check(configuration, load: { _ in throw URLError(.badURL) },
                                                        command: localProbe)
    #expect(missingCapture[.capture]?.status == .failed)
    #expect(missingCapture[.project]?.status == .passed)
}

@Test @MainActor func embeddingsAreOnlyRequiredForEmbeddedRetrieval() async throws {
    let fixture = TemporaryBackend()
    defer { fixture.remove() }
    var configuration = try fixture.configuration()
    let marker = "fictional-embedding"
    let load: BackendDiagnostics.Load = {
        try reply(to: $0, body: #"{"models":[]}"#)
    }

    let bm25 = await BackendDiagnostics.check(configuration, load: load, command: localProbe)
    #expect(bm25[.embeddings]?.status == .notApplicable)
    #expect(bm25[.embeddings]?.requirement == .notApplicable)
    #expect(bm25[.candidate]?.requirement == .optional)
    #expect(bm25[.job]?.requirement == .optional)
    #expect(bm25[.candidate]?.status == .notChecked)
    #expect(bm25[.job]?.status == .notChecked)

    configuration.profile = .hybrid
    let hybrid: BackendDiagnostics.Command = { executable, arguments, _, _ in
        if executable.lastPathComponent == "swift-capture" { return (0, Data()) }
        if arguments.contains("--no-rag") { return (0, try pythonResult(strategy: "disabled")) }
        return (0, try pythonResult(strategy: "hybrid", embedding: marker))
    }
    let missing = await BackendDiagnostics.check(configuration, load: load, command: hybrid)
    #expect(missing[.embeddings]?.status == .failed)
    #expect(missing[.embeddings]?.requirement == .required)
    #expect(missing[.embeddings]?.message.contains("BM25") == true)
    let listed = await BackendDiagnostics.check(configuration, load: {
        try reply(to: $0, body: """
            {"models":[{"key":"\(marker)","type":"embedding","loaded_instances":[{"id":"fixture-instance"}]}]}
            """)
    }, command: hybrid)
    #expect(listed[.embeddings]?.status == .passed)
    #expect(listed[.embeddings]?.message.contains("were not tested") == true)
    let wrongType = await BackendDiagnostics.check(configuration, load: {
        try reply(to: $0, body: """
            {"models":[{"key":"\(marker)","type":"llm","loaded_instances":[{"id":"fixture-instance"}]}]}
            """)
    }, command: hybrid)
    #expect(wrongType[.embeddings]?.status == .failed)

    configuration.rag = false
    let disabled = await BackendDiagnostics.check(configuration, load: load, command: hybrid)
    #expect(disabled[.embeddings]?.status == .notApplicable)
}

@Test @MainActor func diagnosticChecksProfessionalInputsAndSelectedAudioIndependently() async throws {
    let fixture = TemporaryBackend()
    defer { fixture.remove() }
    var configuration = try fixture.configuration()
    let candidate = fixture.project.appending(path: "fictional-candidate.toml")
    let job = fixture.project.appending(path: "fictional-job.md")
    try Data("FICTITIOUS_PRIVATE_CANDIDATE".utf8).write(to: candidate)
    try Data("FICTITIOUS_PRIVATE_JOB".utf8).write(to: job)
    configuration.candidate = candidate
    configuration.jobDescription = job
    configuration.audioSourceId = "app:org.example.fictional"
    let result = await BackendDiagnostics.check(configuration, load: { try reply(to: $0, body: #"{"models":[]}"#) },
                                                command: { executable, arguments, _, _ in
        if executable.lastPathComponent == "swift-capture" {
            #expect(arguments == ["check-audio-source", "app:org.example.fictional"])
            return (75, Data("FICTITIOUS_PRIVATE_AUDIO".utf8))
        }
        #expect(arguments.suffix(4) == ["--candidate", candidate.path, "--job-description", job.path])
        return (0, try pythonResult(candidate: "invalid", job: "valid"))
    })
    #expect(result[.audio]?.status == .failed)
    #expect(result[.capture]?.status == .passed)
    #expect(result[.candidate]?.status == .failed)
    #expect(result[.job]?.status == .passed)
    #expect(result.checks.allSatisfy { !$0.message.contains("FICTITIOUS_PRIVATE") })

    configuration.candidate = nil
    let needsCandidate = await BackendDiagnostics.check(configuration, load: { _ in throw URLError(.badURL) },
                                                       command: { executable, _, _, _ in
        if executable.lastPathComponent == "swift-capture" { return (77, Data()) }
        return (0, try pythonResult(job: "valid"))
    })
    #expect(needsCandidate[.job]?.status == .passed)
    #expect(needsCandidate[.job]?.message.contains("Ranking is inactive") == true)
    #expect(needsCandidate[.audio]?.message.contains("denied source discovery") == true)
}

@Test func diagnosticSubprocessStopsWaitingForAnInheritedPipe() async throws {
    let result = try await DiagnosticCommand.run(URL(fileURLWithPath: "/bin/sh"),
        ["-c", "printf '{\"fixture\":true}'; printf 'FICTITIOUS_PRIVATE_STDERR' >&2"],
        in: FileManager.default.temporaryDirectory)
    #expect(result.status == 0)
    #expect(String(decoding: result.data, as: UTF8.self) == #"{"fixture":true}"#)
    await #expect(throws: DiagnosticCommand.Failure.timeout) {
        try await DiagnosticCommand.run(URL(fileURLWithPath: "/bin/sh"),
            ["-c", "/bin/sleep 1 &"], in: FileManager.default.temporaryDirectory, timeout: .milliseconds(150))
    }
}

@Test @MainActor func staleBackendCheckIsNotShownAfterSettingsChange() async throws {
    let (results, reply) = AsyncStream<BackendDiagnostic>.makeStream()
    let viewModel = SessionViewModel(factory: { _ in DemoBackendClient() }, discoverAudio: { _ in [] },
                                     diagnoseBackend: { _ in
        for await result in results { return result }
        return BackendDiagnostic(checks: [])
    })
    let check = Task { await viewModel.checkBackend() }
    defer {
        reply.finish()
        check.cancel()
    }
    try await waitUntil("diagnostic in progress") { viewModel.isCheckingBackend }
    viewModel.configuration.model = .qwen27B
    reply.yield(BackendDiagnostic(checks: [.init(.generation, .passed, "Fixture")]))
    await check.value
    #expect(viewModel.backendCheck == nil)
    #expect(!viewModel.isCheckingBackend)
}

private func reply(to request: URLRequest, status: Int = 200, body: String = "") throws -> (Data, URLResponse) {
    let url = try #require(request.url)
    let response = try #require(HTTPURLResponse(url: url, statusCode: status, httpVersion: nil, headerFields: nil))
    return (Data(body.utf8), response)
}

@Test @MainActor func openAIProbeSeparatesAvailabilityFromAuthenticationAndLocalEmbeddingChecks() async throws {
    let fixture = TemporaryBackend()
    defer { fixture.remove() }
    var configuration = try fixture.configuration()
    configuration.provider = .openAI
    configuration.openAIModel = "gpt-5.2"
    let command: BackendDiagnostics.Command = { executable, _, _, environment in
        #expect(environment?["OPENAI_API_KEY"] == nil)
        if executable.lastPathComponent == "swift-capture" { return (0, Data()) }
        #expect(environment?["IC_GENERATION_MODEL"] == "gpt-5.2")
        #expect(environment?["IC_LMSTUDIO_BASE_URL"] == "http://127.0.0.1:1234/v1")
        return (0, try pythonResult(strategy: "hybrid", embedding: "fixture-embedding"))
    }
    let failureCases: [(Int, String, String)] = [
        (401, "invalid_api_key", "rejected the credential"),
        (403, "permission_denied", "denied access"),
        (403, "model_not_found", "unavailable"),
        (404, "model_not_found", "unavailable"),
        (429, "insufficient_quota", "spending limit"),
        (429, "rate_limit_exceeded", "rate limited"),
        (503, "internal_error", "service error"),
    ]
    for (status, code, message) in failureCases + [(200, "", "accessible")] {
        let result = await BackendDiagnostics.check(configuration, load: { request in
            let url = try #require(request.url)
            let data: Data
            let statusCode: Int
            if url.host == "api.openai.com" {
                #expect(url.absoluteString == "https://api.openai.com/v1/models/gpt-5.2")
                #expect(request.httpMethod == "GET")
                #expect(request.httpBody == nil)
                #expect(request.value(forHTTPHeaderField: "Authorization") == "Bearer fixture-key")
                data = status == 200 ? Data(#"{"id":"gpt-5.2"}"#.utf8)
                    : Data("""
                        {"error":{"code":"\(code)","message":"fixture-key"}}
                        """.utf8)
                statusCode = status
            } else {
                #expect(url.host == "127.0.0.1")
                #expect(request.value(forHTTPHeaderField: "Authorization") != "Bearer fixture-key")
                data = Data(#"{"models":[{"key":"fixture-embedding","type":"embedding","loaded_instances":[{"id":"instance"}]}]}"#.utf8)
                statusCode = 200
            }
            return (data, try #require(HTTPURLResponse(url: url, statusCode: statusCode, httpVersion: nil, headerFields: nil)))
        }, readOpenAIKey: { "fixture-key" }, command: command)
        #expect(result[.embeddings]?.status == .passed)
        let check: BackendDiagnostic.Check.Component = status == 200 || code == "model_not_found" ? .generation : .openAI
        #expect(result[check]?.message.contains(message) == true)
        #expect(result[check]?.status == (status == 200 ? .passed : .failed))
        #expect(!result.checks.contains { $0.message.contains("fixture-key") })
    }

    configuration.rag = false
    let missing = await BackendDiagnostics.check(configuration, load: { _ in
        Issue.record("A missing credential must not initiate an OpenAI request")
        throw URLError(.notConnectedToInternet)
    }, readOpenAIKey: { nil }, command: command)
    #expect(missing[.openAI]?.message.contains("Save an OpenAI API key") == true)
    let offline = await BackendDiagnostics.check(configuration, load: { _ in
        throw URLError(.notConnectedToInternet)
    }, readOpenAIKey: { "fixture-key" }, command: command)
    #expect(offline[.openAI]?.message.contains("Could not connect") == true)
}

@Test @MainActor func claudeLaunchUsesTheCloudGateAndKeepsTheModelChoice() throws {
    let fixture = TemporaryBackend()
    defer { fixture.remove() }
    var configuration = try fixture.configuration()
    configuration.provider = .anthropic
    configuration.anthropicModel = "claude-haiku-5-5"
    #expect(throws: BackendLaunchError.cloudConsentRequired) { try BackendLaunch.resolve(configuration) }
    configuration.cloudSharing = .init()
    let launch = try BackendLaunch.resolve(configuration)
    #expect(launch.arguments.contains("--cloud-authorized"))
    #expect(launch.arguments.contains("--openai-key-stdin"))
    #expect(launch.environment["IC_GENERATION_PROVIDER"] == "anthropic")
    #expect(launch.environment["IC_GENERATION_MODEL"] == "claude-haiku-5-5")
    #expect(launch.environment["OPENAI_API_KEY"] == nil)
    let restored = try JSONDecoder().decode(SessionConfiguration.self, from: JSONEncoder().encode(configuration))
    #expect(restored.provider == .anthropic && restored.anthropicModel == "claude-haiku-5-5")
    var local = configuration
    local.provider = .lmStudio
    var environment = ["ANTHROPIC_API_KEY": "fixture-key"]
    BackendLaunch.configureGeneration(local, endpoint: nil, environment: &environment)
    #expect(environment["ANTHROPIC_API_KEY"] == nil)
}

@Test @MainActor func openAILaunchRequiresSessionConsentAndKeepsSettingsNonSecret() throws {
    let fixture = TemporaryBackend()
    defer { fixture.remove() }
    var configuration = try fixture.configuration()
    configuration.provider = .openAI
    configuration.openAIModel = "gpt-5.2"
    configuration.openAIMaxOutputTokens = 512
    configuration.openAIMaxCalls = 3
    #expect(throws: BackendLaunchError.cloudConsentRequired) { try BackendLaunch.resolve(configuration) }
    configuration.cloudSharing = .init()
    configuration.cloudSharing?.question = false
    #expect(throws: BackendLaunchError.cloudConsentRequired) { try BackendLaunch.resolve(configuration) }
    configuration.cloudSharing?.question = true
    configuration.cloudSharing?.technicalEvidence = true
    let launch = try BackendLaunch.resolve(configuration)
    #expect(launch.arguments.contains("--cloud-authorized"))
    #expect(launch.arguments.contains("--share-question"))
    #expect(launch.arguments.contains("--share-technical-evidence"))
    #expect(!launch.arguments.contains("--share-professional-records"))
    #expect(!launch.arguments.contains("--share-recent-context"))
    #expect(launch.arguments.contains("--openai-key-stdin"))
    #expect(launch.environment["OPENAI_API_KEY"] == nil)
    #expect(launch.environment["IC_GENERATION_MODEL"] == "gpt-5.2")
    #expect(launch.environment["IC_OPENAI_MAX_OUTPUT_TOKENS"] == "512")
    #expect(launch.environment["IC_OPENAI_MAX_CALLS"] == "3")
    let data = try JSONEncoder().encode(configuration)
    let restored = try JSONDecoder().decode(SessionConfiguration.self, from: data)
    #expect(restored.provider == .openAI)
    #expect(restored.openAIModel == "gpt-5.2")
    #expect(restored.openAIMaxOutputTokens == 512)
    #expect(restored.openAIMaxCalls == 3)
    #expect(restored.cloudSharing == nil)
}
