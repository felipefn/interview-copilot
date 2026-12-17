import Foundation

public struct BackendDiagnostic: Equatable, Sendable {
    public struct Check: Equatable, Identifiable, Sendable {
        public enum Component: String, Sendable {
            case session = "Session settings", project = "Project", launcher = "Python or uv", capture = "Swift Capture", server = "LM Studio"
            case generation = "Generation model", embeddings = "Embedding model", candidate = "Candidate profile"
            case openAI = "OpenAI", claude = "Claude API"
            case job = "Job description", audio = "Audio source"
        }

        public enum Requirement: String, Sendable {
            case required = "Required", optional = "Optional", notApplicable = "Not applicable"
            case undetermined = "Requirement undetermined"
        }

        public enum Status: String, Sendable {
            case passed = "Passed", warning = "Warning", failed = "Failed"
            case notChecked = "Not checked", notApplicable = "Not applicable"

            public var icon: String {
                switch self {
                case .passed: "checkmark.circle"
                case .warning: "exclamationmark.triangle"
                case .failed: "xmark.circle"
                case .notChecked, .notApplicable: "minus.circle"
                }
            }
        }

        public let id: Component
        public let requirement: Requirement
        public let status: Status
        public let message: String

        init(_ id: Component, _ status: Status, _ message: String, requirement: Requirement = .required) {
            self.id = id
            self.requirement = requirement
            self.status = status
            self.message = message
        }
    }

    public let checks: [Check]
}

enum BackendDiagnostics {
    typealias Load = @Sendable (URLRequest) async throws -> (Data, URLResponse)
    typealias Command = @Sendable (URL, [String], URL, [String: String]?) async throws -> (status: Int32, data: Data)
    private typealias Check = BackendDiagnostic.Check

    static func check(_ configuration: SessionConfiguration) async -> BackendDiagnostic {
        let transport = URLSessionConfiguration.ephemeral
        transport.timeoutIntervalForResource = 6
        transport.connectionProxyDictionary = [:]
        let session = URLSession(configuration: transport, delegate: LocalRequestDelegate(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        return await check(configuration, load: { try await session.data(for: $0) })
    }

    @concurrent
    static func check(
        _ configuration: SessionConfiguration,
        load: Load,
        readOpenAIKey: @Sendable () throws -> String? = { try OpenAICredentials().read() },
        readClaudeKey: @Sendable () throws -> String? = { try OpenAICredentials.anthropic.read() },
        command: Command = { try await DiagnosticCommand.run($0, $1, in: $2, environment: $3) }
    ) async -> BackendDiagnostic {
        var localEnvironment = ProcessInfo.processInfo.environment
        let key = localEnvironment.removeValue(forKey: "IC_LMSTUDIO_API_KEY")
        localEnvironment.removeValue(forKey: "OPENAI_API_KEY")
        localEnvironment.removeValue(forKey: "ANTHROPIC_API_KEY")
        let environment = localEnvironment
        let cloud = configuration.provider.isCloud
        async let localCatalog = cloud && !configuration.rag ? nil : catalog(configuration, key: key, load: load)
        async let cloudChecks = cloudCheck(configuration, readOpenAIKey: readOpenAIKey, readClaudeKey: readClaudeKey, load: load)

        let home = FileManager.default.homeDirectoryForCurrentUser
        let project = try? BackendLaunch.project(configuration.project, home: home, bundle: Bundle.main.bundleURL)
        let launcher = Result { try BackendLaunch.launcher(configuration.launcher, in: project) }
        let capture = project.flatMap { try? BackendLaunch.captureBinary(in: $0) }
        let candidate = configuration.candidate.flatMap { $0.isReadableLocalFile ? $0 : nil }
        let job = configuration.jobDescription.flatMap { $0.isReadableLocalFile ? $0 : nil }
        async let audio = checkAudio(configuration.audioSourceId, project: project, capture: capture, environment: environment, command: command)

        var probe: PythonProbe?
        if let project, case .success(let launcher) = launcher {
            var arguments = launcher.arguments + ["check-backend", "--profile", configuration.profile.rawValue]
            if !configuration.rag { arguments.append("--no-rag") }
            if let candidate { arguments += ["--candidate", candidate.path] }
            if let job { arguments += ["--job-description", job.path] }
            var offline = environment
            offline["UV_OFFLINE"] = "1"
            offline["UV_PYTHON_DOWNLOADS"] = "never"
            offline["PYTHONDONTWRITEBYTECODE"] = "1"
            BackendLaunch.configureGeneration(
                configuration, endpoint: SessionConfiguration.localEndpoint(configuration.endpoint), environment: &offline
            )
            if let reply = try? await command(launcher.executable, arguments, project, offline), reply.status == 0 {
                probe = try? JSONDecoder().decode(PythonProbe.self, from: reply.data)
            }
        }
        let catalog = await localCatalog
        let openAI = await cloudChecks
        let captureCheck: Check
        let audioResult = await audio
        if let audioResult {
            captureCheck = audioResult.capture
        } else if project == nil {
            captureCheck = Check(.capture, .notChecked, "Choose the project folder to locate Swift Capture.")
        } else {
            captureCheck = Check(.capture, .failed, BackendLaunchError.missingCapture.localizedDescription)
        }
        let generation = openAI?.generation ?? modelCheck(.generation, model: configuration.generationModel, catalog: catalog?.models)
        let embedding: Check
        switch (configuration.rag, probe?.strategy) {
        case (false, _), (_, .disabled):
            embedding = Check(.embeddings, .notApplicable, "Technical retrieval is disabled.", requirement: .notApplicable)
        case (_, .bm25):
            embedding = Check(.embeddings, .notApplicable, "BM25 runs without embeddings.", requirement: .notApplicable)
        case (_, .semantic), (_, .hybrid):
            embedding = modelCheck(.embeddings, model: probe?.embeddingModel, catalog: catalog?.models)
        default:
            embedding = Check(.embeddings, .notChecked,
                              "Fix the project or launcher to determine whether retrieval needs embeddings.",
                              requirement: .undetermined)
        }

        var checks = [
            checkProject(project, probe: probe),
            checkLauncher(launcher, project: project, probe: probe),
            captureCheck, generation, embedding,
            checkCandidate(configuration.candidate, accessible: candidate != nil, result: probe?.candidate),
            checkJob(configuration.jobDescription, accessible: job != nil, result: probe?.job,
                     candidateConfigured: configuration.candidate != nil),
            audioResult?.source ?? Check(.audio, .notChecked, "Locate Swift Capture to check this source. Capture permission was not tested."),
        ]
        if let openAI { checks.insert(openAI.server, at: 3) }
        if let catalog {
            let check = catalog.server
            if cloud {
                checks.insert(Check(check.id, check.status, check.message, requirement: .optional), at: 4)
            } else {
                checks.insert(check, at: 3)
            }
        }
        if cloud && !configuration.hasValidCloudLimits {
            checks.append(Check(.session, .failed, BackendLaunchError.invalidCloudLimits.localizedDescription))
        }
        if !configuration.questionSilenceMS.isFinite || configuration.questionSilenceMS <= 0 {
            checks.append(Check(.session, .failed, BackendLaunchError.invalidSilenceInterval.localizedDescription))
        }
        return BackendDiagnostic(checks: checks)
    }

    private static func cloudCheck(
        _ configuration: SessionConfiguration, readOpenAIKey: () throws -> String?,
        readClaudeKey: () throws -> String?, load: Load
    ) async -> (server: Check, generation: Check)? {
        switch configuration.provider {
        case .lmStudio: nil
        case .openAI: await openAICheck(configuration, readKey: readOpenAIKey, load: load)
        case .anthropic: await claudeCheck(configuration, readKey: readClaudeKey, load: load)
        }
    }

    /// Reads model metadata only, which the Claude API does not bill.
    private static func claudeCheck(
        _ configuration: SessionConfiguration, readKey: () throws -> String?, load: Load
    ) async -> (server: Check, generation: Check) {
        let unchecked = Check(.generation, .notChecked, "Model access could not be verified.")
        let key: String
        do {
            guard let saved = try readKey() else {
                return (Check(.claude, .notChecked,
                              "No key saved. The session uses `ant auth login` or ANTHROPIC_API_KEY credentials when present."),
                        Check(.generation, .notChecked, "Model access is verified when the session starts."))
            }
            guard OpenAICredentials.valid(saved) else { throw OpenAICredentials.CredentialError.invalid }
            key = saved
        } catch {
            return (Check(.claude, .failed, "Could not read a valid Claude API key from macOS Keychain."), unchecked)
        }
        let model = configuration.generationModel
        guard SessionConfiguration.validOpenAIModel(model),
              let url = URL(string: "https://api.anthropic.com/v1/models/" + model) else {
            return (Check(.claude, .notChecked, "Enter a valid model ID to verify the credential."),
                    Check(.generation, .failed, BackendLaunchError.invalidOpenAIModel.localizedDescription))
        }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 5)
        request.setValue(key, forHTTPHeaderField: "x-api-key")
        request.setValue("2023-06-01", forHTTPHeaderField: "anthropic-version")
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await load(request)
        } catch {
            return (Check(.claude, .failed, "Could not connect to the Claude API. Check the network and try again."), unchecked)
        }
        guard let http = response as? HTTPURLResponse else {
            return (Check(.claude, .failed, "The Claude API returned an invalid response."), unchecked)
        }
        let reached = Check(.claude, .passed, "The Claude API model endpoint answered the request.")
        switch http.statusCode {
        case 200:
            guard let entry = try? JSONDecoder().decode(ModelCatalog.Entry.self, from: data), entry.id == model else {
                return (Check(.claude, .failed, "The Claude API returned invalid model metadata."), unchecked)
            }
            return (reached, Check(.generation, .passed, "The model is accessible to this key. Generation was not tested."))
        case 401:
            return (Check(.claude, .failed, "The Claude API rejected the credential. Replace or verify the API key."), unchecked)
        case 403:
            return (Check(.claude, .failed, "The Claude API denied access. Check workspace and key permissions."), unchecked)
        case 404:
            return (reached, Check(.generation, .failed, "The selected model is unavailable to this Claude API account."))
        case 429:
            return (Check(.claude, .failed, "The Claude API rate limited the credential check."), unchecked)
        case 500...599:
            return (Check(.claude, .failed, "The Claude API reported a service error (HTTP \(http.statusCode))."), unchecked)
        default:
            return (Check(.claude, .failed, "The Claude API model check returned HTTP \(http.statusCode)."), unchecked)
        }
    }

    private static func openAICheck(
        _ configuration: SessionConfiguration, readKey: () throws -> String?, load: Load
    ) async -> (server: Check, generation: Check) {
        let unchecked = Check(.generation, .notChecked, "Model access could not be verified.")
        let key: String
        do {
            guard let saved = try readKey() else {
                return (Check(.openAI, .failed, BackendLaunchError.missingOpenAIKey.localizedDescription), unchecked)
            }
            guard OpenAICredentials.valid(saved) else { throw OpenAICredentials.CredentialError.invalid }
            key = saved
        } catch {
            return (Check(.openAI, .failed, "Could not read a valid OpenAI key from macOS Keychain."), unchecked)
        }
        let model = configuration.generationModel
        guard SessionConfiguration.validOpenAIModel(model),
              let url = URL(string: "https://api.openai.com/v1/models/" + model) else {
            return (Check(.openAI, .notChecked, "Enter a valid model ID to verify the credential."),
                    Check(.generation, .failed, BackendLaunchError.invalidOpenAIModel.localizedDescription))
        }
        var request = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 5)
        request.setValue("Bearer \(key)", forHTTPHeaderField: "Authorization")
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await load(request)
        } catch {
            return (Check(.openAI, .failed, "Could not connect to OpenAI. Check the network and try again."), unchecked)
        }
        let reached = Check(.openAI, .passed, "The OpenAI model endpoint answered the request.")
        guard let http = response as? HTTPURLResponse else {
            return (Check(.openAI, .failed, "OpenAI returned an invalid response."), unchecked)
        }
        let code = (try? JSONDecoder().decode(OpenAIProbeError.self, from: data))?.error.code
        if [400, 403, 404].contains(http.statusCode) && code == "model_not_found" {
            return (reached, Check(.generation, .failed, "The selected model is unavailable to this OpenAI project."))
        }
        switch http.statusCode {
        case 200:
            guard let entry = try? JSONDecoder().decode(ModelCatalog.Entry.self, from: data), entry.id == model else {
                return (Check(.openAI, .failed, "OpenAI returned invalid model metadata."), unchecked)
            }
            return (reached, Check(.generation, .passed, "The model is accessible to this key. Generation was not tested."))
        case 401:
            return (Check(.openAI, .failed, "OpenAI rejected the credential. Replace or verify the API key."), unchecked)
        case 403:
            return (Check(.openAI, .failed, "OpenAI denied access. Check project and key permissions."), unchecked)
        case 404:
            return (reached, Check(.generation, .failed, "The selected model is unavailable to this OpenAI project."))
        case 429:
            let quotaCodes = ["insufficient_quota", "credit_balance_exhausted", "billing_hard_limit_reached",
                              "organization_usage_limit_exceeded"]
            let message = code.map(quotaCodes.contains) == true
                ? "The OpenAI project reached its quota or spending limit."
                : "OpenAI rate limited the credential check."
            return (Check(.openAI, .failed, message), unchecked)
        case 500...599:
            return (Check(.openAI, .failed, "OpenAI reported a service error (HTTP \(http.statusCode))."), unchecked)
        default:
            return (Check(.openAI, .failed, "The OpenAI model check returned HTTP \(http.statusCode)."), unchecked)
        }
    }

    private struct OpenAIProbeError: Decodable {
        struct Detail: Decodable { let code: String? }
        let error: Detail
    }

    private struct PythonProbe: Decodable {
        enum FileStatus: String, Decodable { case valid, invalid, unreadable }
        enum Strategy: String, Decodable { case disabled, bm25, semantic, hybrid }
        let project: FileStatus
        let candidate: FileStatus?
        let job: FileStatus?
        let strategy: Strategy
        let embeddingModel: String?

        enum CodingKeys: String, CodingKey {
            case project, candidate, job, strategy
            case embeddingModel = "embedding_model"
        }
    }

    private static func checkProject(_ project: URL?, probe: PythonProbe?) -> Check {
        guard project != nil else {
            return Check(.project, .failed, BackendLaunchError.missingProject.localizedDescription)
        }
        switch probe?.project {
        case .valid: return Check(.project, .passed, "Project files and selected profile passed parsing.")
        case .invalid, .unreadable:
            return Check(.project, .failed, "Review pyproject.toml and the profile TOML files in knowledge/profiles.")
        case nil: return Check(.project, .notChecked, "Project files are accessible. Fix the launcher to validate them.")
        }
    }

    private static func checkLauncher(
        _ result: Result<(executable: URL, arguments: [String]), any Error>, project: URL?, probe: PythonProbe?
    ) -> Check {
        switch result {
        case .failure(let error):
            return Check(.launcher, .failed, (error as? BackendLaunchError ?? .missingLauncher).localizedDescription)
        case .success where project == nil:
            return Check(.launcher, .notChecked, "Executable found. Choose the project folder to test it.")
        case .success where probe != nil:
            return Check(.launcher, .passed, "The selected launcher ran the Python backend probe.")
        case .success:
            return Check(.launcher, .failed, "The executable could not run the local probe. Run uv sync in the project or select its Python 3.12+ environment.")
        }
    }

    private static func checkCandidate(_ file: URL?, accessible: Bool, result: PythonProbe.FileStatus?) -> Check {
        let managed = ProfessionalProfileStore.usesManagedFormat(file)
        let status: Check.Status
        let message: String
        switch (file != nil, accessible, result) {
        case (false, _, _): (status, message) = (.notChecked, "No candidate file selected.")
        case (_, false, _): (status, message) = (.failed, BackendLaunchError.unreadableCandidate.localizedDescription)
        case (_, _, .valid): (status, message) = (.passed, "Candidate profile and confirmed records passed validation.")
        case (_, _, .invalid):
            (status, message) = (.failed, managed
                ? "The saved profile is invalid. Review its records in My Professional Profile or select another profile."
                : "Fix the Candidate TOML syntax or confirmed records. Check version = 1 and any résumé references.")
        case (_, _, .unreadable):
            (status, message) = (.failed, managed
                ? BackendLaunchError.unreadableCandidate.localizedDescription
                : "The backend could not read the Candidate TOML or a referenced résumé. Check file access and imported résumé references.")
        default: (status, message) = (.notChecked, "File is accessible. Fix the project or launcher to validate the candidate profile.")
        }
        return Check(.candidate, status, message, requirement: .optional)
    }

    private static func checkJob(
        _ file: URL?, accessible: Bool, result: PythonProbe.FileStatus?, candidateConfigured: Bool
    ) -> Check {
        let status: Check.Status
        let message: String
        switch (file != nil, accessible, result) {
        case (false, _, _): (status, message) = (.notChecked, "No job description selected.")
        case (_, false, _), (_, _, .unreadable):
            (status, message) = (.failed, BackendLaunchError.unreadableJobDescription.localizedDescription)
        case (_, _, .valid): (status, message) = (.passed, "The job description was read successfully.")
        case (_, _, .invalid):
            (status, message) = (.failed, JobDescriptionStore.usesManagedFormat(file)
                ? "The saved job description is invalid. Review it in the job editor or import another file."
                : "Save the job description as UTF-8 text or choose another file.")
        default: (status, message) = (.notChecked, "File is accessible. Fix the project or launcher to verify reading it.")
        }
        let inactive = file != nil && !candidateConfigured
        return Check(.job, status, inactive ? message + " Ranking is inactive without a candidate profile." : message,
                     requirement: .optional)
    }

    private static func checkAudio(
        _ id: String, project: URL?, capture: URL?, environment: [String: String], command: Command
    ) async -> (capture: Check, source: Check)? {
        guard let project, let capture else { return nil }
        guard SessionConfiguration.validAudioSource(id) else {
            return (Check(.capture, .notChecked, "Executable found. Select a valid source to test discovery."),
                    Check(.audio, .failed, "Choose System Audio or refresh the app audio sources."))
        }
        let status: Int32
        do {
            status = try await command(capture, ["check-audio-source", id], project, environment).status
        } catch {
            return (Check(.capture, .failed, "Swift Capture could not run the source check. Rebuild swift-capture and try again."),
                    Check(.audio, .notChecked, "Source discovery did not finish. Capture permission was not tested."))
        }
        let captureCheck: Check
        let source: Check
        switch status {
        case 0:
            captureCheck = Check(.capture, .passed, "Swift Capture ran the source discovery command.")
            source = Check(.audio, .passed, id == "system"
                           ? "Core Audio found a default output device. Recording permission was not tested."
                           : "Core Audio found the selected source. Recording permission was not tested.")
        case 75:
            captureCheck = Check(.capture, .passed, "Swift Capture ran the source discovery command.")
            source = Check(.audio, .failed, id == "system"
                           ? "No default output device was found. Select an output in System Settings → Sound."
                           : "Selected source was not found. Open the app, play audio, then refresh Audio source.")
        case 77, 78:
            captureCheck = Check(.capture, .passed, "Swift Capture ran the source discovery command.")
            source = Check(.audio, .failed, status == 77
                           ? "Core Audio denied source discovery. Check Screen & System Audio Recording in System Settings."
                           : "Core Audio could not inspect the source. Check the output device and retry.")
        default:
            captureCheck = Check(.capture, .failed, "Swift Capture could not check the source. Rebuild it and use macOS 26 or later.")
            source = Check(.audio, .notChecked, "Source discovery did not finish. Capture permission was not tested.")
        }
        return (captureCheck, source)
    }

    private enum ModelCatalog {
        struct Entry: Decodable {
            let id: String
        }
        struct NativeEntry: Decodable {
            let key: String
            let type: String?
            let loadedInstances: [Entry]
        }
        struct Native: Decodable { let models: [NativeEntry] }
        struct Compatible: Decodable { let data: [Entry] }

        enum Availability { case loaded, downloaded, listed, missing, wrongType }
        case native([NativeEntry]), compatible([Entry])

        func availability(_ model: String, type: String) -> Availability {
            switch self {
            case .native(let entries):
                let matches = entries.filter { entry in
                    entry.key == model || entry.loadedInstances.contains { $0.id == model }
                }
                let compatible = matches.filter { $0.type == nil || $0.type == type }
                if compatible.contains(where: { !$0.loadedInstances.isEmpty }) { return .loaded }
                if !compatible.isEmpty { return .downloaded }
                return matches.isEmpty ? .missing : .wrongType
            case .compatible(let entries):
                return entries.contains { $0.id == model } ? .listed : .missing
            }
        }
    }

    private static func catalog(
        _ configuration: SessionConfiguration, key: String?, load: Load
    ) async -> (server: Check, models: ModelCatalog?) {
        guard let endpoint = SessionConfiguration.localEndpoint(configuration.endpoint),
              var url = URLComponents(string: endpoint) else {
            return (Check(.server, .failed, BackendLaunchError.invalidEndpoint.localizedDescription), nil)
        }
        url.path = configuration.api == .native ? "/api/v1/models" : "/v1/models"
        guard let catalog = url.url else {
            return (Check(.server, .failed, BackendLaunchError.invalidEndpoint.localizedDescription), nil)
        }
        var request = URLRequest(url: catalog, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 4)
        let token = key?.trimmingCharacters(in: .whitespacesAndNewlines)
        request.setValue("Bearer \(token.flatMap { $0.isEmpty ? nil : $0 } ?? "lm-studio")", forHTTPHeaderField: "Authorization")
        let data: Data
        let response: URLResponse
        do {
            (data, response) = try await load(request)
        } catch {
            return (Check(.server, .failed, "Could not connect to LM Studio. Start its local server and check the URL."), nil)
        }
        guard let http = response as? HTTPURLResponse else {
            return (Check(.server, .failed, "The endpoint did not return HTTP. Check the local LM Studio URL."), nil)
        }
        switch http.statusCode {
        case 401, 403:
            return (Check(.server, .failed, "Server reached, but access was denied. Check the app’s IC_LMSTUDIO_API_KEY environment variable."), nil)
        case 200: break
        default:
            return (Check(.server, .failed, "Server reached, but its model endpoint returned HTTP \(http.statusCode). Check the API selection and LM Studio server."), nil)
        }
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        let models: ModelCatalog?
        switch configuration.api {
        case .native: models = (try? decoder.decode(ModelCatalog.Native.self, from: data)).map { .native($0.models) }
        case .openai: models = (try? decoder.decode(ModelCatalog.Compatible.self, from: data)).map { .compatible($0.data) }
        }
        guard let models else {
            return (Check(.server, .failed, "Server reached, but its model catalog is invalid. Check the API selection and LM Studio version."), nil)
        }
        return (Check(.server, .passed, "The local server answered the model catalog request."), models)
    }

    private static func modelCheck(_ component: Check.Component, model: String?, catalog: ModelCatalog?) -> Check {
        guard let model, !model.isEmpty, let catalog else {
            return Check(component, .notChecked, "Configured. Fix the LM Studio check or backend configuration to verify availability.")
        }
        let embeddings = component == .embeddings
        let use = embeddings ? "Embedding requests were not tested." : "Generation was not tested."
        let fallback = embeddings ? " Technical retrieval can fall back to BM25." : ""
        switch catalog.availability(model, type: embeddings ? "embedding" : "llm") {
        case .loaded:
            return Check(component, .passed, "The catalog reports the model is loaded. \(use)")
        case .listed:
            return Check(component, .passed, "The OpenAI-compatible catalog lists the model. Loading and execution were not tested.")
        case .downloaded:
            return Check(component, .warning, "Model downloaded in LM Studio. Load it if automatic loading is disabled. \(use)")
        case .missing, .wrongType:
            return Check(component, .failed, embeddings
                         ? "The configured embedding model is missing from this catalog or has the wrong type. Check IC_EMBEDDING_MODEL and download or load the matching embedding model in LM Studio." + fallback
                         : "The selected generation model is missing from this catalog or has the wrong type. Download or load it in LM Studio, or choose another model in Practice setup.")
        }
    }
}

private final class LocalRequestDelegate: NSObject, URLSessionTaskDelegate {
    func urlSession(
        _ session: URLSession, task: URLSessionTask,
        willPerformHTTPRedirection response: HTTPURLResponse, newRequest request: URLRequest,
        completionHandler: @escaping @Sendable (URLRequest?) -> Void
    ) {
        completionHandler(nil)
    }
}
