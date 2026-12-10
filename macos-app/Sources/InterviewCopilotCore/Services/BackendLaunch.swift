import Foundation

struct BackendLaunch {
    let executable: URL
    let arguments: [String]
    let directory: URL
    let environment: [String: String]

    static func resolve(_ configuration: SessionConfiguration) throws -> Self {
        let files = FileManager.default
        let home = files.homeDirectoryForCurrentUser
        let repo = try project(configuration.project, home: home, bundle: Bundle.main.bundleURL)
        let endpoint = configuration.endpoint.trimmingCharacters(in: .whitespacesAndNewlines)
        guard let url = URLComponents(string: endpoint),
              url.scheme == "http", let host = url.host,
              ["127.0.0.1", "localhost", "::1", "[::1]"].contains(host.lowercased()),
              url.user == nil, url.password == nil, url.query == nil, url.fragment == nil else {
            throw BackendLaunchError.invalidEndpoint
        }

        let localPython = repo.appending(path: ".venv/bin/python")
        let uvCandidates = [
            URL(fileURLWithPath: "/opt/homebrew/bin/uv"), URL(fileURLWithPath: "/usr/local/bin/uv"),
            home.appending(path: ".local/bin/uv"), home.appending(path: ".cargo/bin/uv"),
        ]
        let executable = configuration.launcher ?? ([localPython] + uvCandidates)
            .first { files.isExecutableFile(atPath: $0.path) }
        guard let executable, files.isExecutableFile(atPath: executable.path) else {
            throw BackendLaunchError.missingLauncher
        }

        let swiftCapture = repo.appending(path: "swift-capture/.build/debug/swift-capture")
        guard files.isExecutableFile(atPath: swiftCapture.path) else { throw BackendLaunchError.missingCapture }

        var arguments: [String]
        switch executable.lastPathComponent {
        case "uv":
            arguments = ["run", "--no-sync", "interview-copilot"]
        case "interview-copilot":
            arguments = []
        case let name where name.hasPrefix("python"):
            arguments = ["-c", "from interview_copilot import main; main()"]
        default:
            throw BackendLaunchError.unsupportedLauncher
        }

        arguments += ["live", "--json", "--profile", configuration.profile.rawValue, "--language", "en-US",
                      "--swift-binary", swiftCapture.path, configuration.autoQuestion ? "--auto-question" : "--no-auto-question",
                      "--answer-style", configuration.answerStyle.rawValue]
        if !configuration.rag { arguments.append("--no-rag") }
        if let candidate = configuration.candidate {
            arguments += ["--candidate", candidate.path]
            if let job = configuration.jobDescription { arguments += ["--job-description", job.path] }
        } else if configuration.jobDescription != nil {
            throw BackendLaunchError.missingCandidate
        }

        var environment = ProcessInfo.processInfo.environment
        environment["IC_LMSTUDIO_BASE_URL"] = endpoint
        environment["IC_LMSTUDIO_MODEL"] = configuration.model.rawValue
        environment["IC_LMSTUDIO_BACKEND"] = configuration.api.rawValue
        // Native Qwen 9B uses the configured local template with thinking disabled.
        environment["IC_DISABLE_THINKING"] = configuration.model == .qwen9B && configuration.api == .native ? "0" : "1"
        return Self(executable: executable, arguments: arguments, directory: repo, environment: environment)
    }

    static func project(_ explicit: URL?, home: URL, bundle: URL) throws -> URL {
        func isProject(_ url: URL) -> Bool {
            let files = FileManager.default
            return files.fileExists(atPath: url.appending(path: "pyproject.toml").path)
                && files.fileExists(atPath: url.appending(path: "knowledge/profiles").path)
                && files.fileExists(atPath: url.appending(path: "swift-capture/Package.swift").path)
        }
        if let explicit {
            guard isProject(explicit) else { throw BackendLaunchError.missingProject }
            return explicit
        }
        var dir = bundle.standardizedFileURL
        while dir.path != "/" {
            if isProject(dir) { return dir }
            dir.deleteLastPathComponent()
        }
        let developmentProject = home.appending(path: "Developer/interview-copilot")
        guard isProject(developmentProject) else { throw BackendLaunchError.missingProject }
        return developmentProject
    }
}

public enum BackendLaunchError: LocalizedError {
    case missingProject, missingLauncher, unsupportedLauncher, missingCapture, invalidEndpoint, missingCandidate
    case exited(Int32)
    case commandUnavailable

    public var errorDescription: String? {
        switch self {
        case .missingProject: "Choose the Interview Copilot project folder in the sidebar."
        case .missingLauncher: "Run uv sync in the project or select an executable Python, uv, or interview-copilot launcher."
        case .unsupportedLauncher: "Select a Python, uv, or interview-copilot executable."
        case .missingCapture: "Build the capture CLI with swift build --package-path swift-capture."
        case .invalidEndpoint: "Use a local LM Studio HTTP URL, for example http://127.0.0.1:1234/v1."
        case .missingCandidate: "Select a candidate profile before adding a job description."
        case .exited(let status): "The backend process exited with status \(status)."
        case .commandUnavailable: "The backend is no longer accepting commands."
        }
    }
}
