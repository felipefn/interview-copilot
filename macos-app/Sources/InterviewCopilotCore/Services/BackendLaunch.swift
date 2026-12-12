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
        guard let endpoint = SessionConfiguration.localEndpoint(configuration.endpoint) else {
            throw BackendLaunchError.invalidEndpoint
        }
        guard configuration.questionSilenceMS.isFinite, configuration.questionSilenceMS > 0 else {
            throw BackendLaunchError.invalidSilenceInterval
        }

        let launcher = try launcher(configuration.launcher, in: repo)
        let swiftCapture = try captureBinary(in: repo)
        var arguments = launcher.arguments

        arguments += ["live", "--json", "--profile", configuration.profile.rawValue, "--language", "en-US",
                      "--swift-binary", swiftCapture.path, configuration.autoQuestion ? "--auto-question" : "--no-auto-question",
                      "--answer-style", configuration.answerStyle.rawValue,
                      "--question-silence-ms", String(configuration.questionSilenceMS)]
        if configuration.englishLevel != .c1 {
            arguments += ["--english-level", configuration.englishLevel.rawValue]
        }
        if configuration.technicalDepth != .adaptive {
            arguments += ["--technical-depth", configuration.technicalDepth.rawValue]
        }
        if !configuration.rag { arguments.append("--no-rag") }
        if configuration.inspectAnswers { arguments.append("--inspect-answers") }
        if !configuration.normalizeTechnicalTerms { arguments.append("--no-normalization") }
        if configuration.audioSourceId != "system" {
            arguments += ["--audio-source", configuration.audioSourceId]
        }
        if let candidate = configuration.candidate {
            guard candidate.isReadableLocalFile else { throw BackendLaunchError.unreadableCandidate }
            arguments += ["--candidate", candidate.path]
            if let job = configuration.jobDescription {
                guard job.isReadableLocalFile else { throw BackendLaunchError.unreadableJobDescription }
                arguments += ["--job-description", job.path]
            }
        } else if configuration.jobDescription != nil {
            throw BackendLaunchError.missingCandidate
        }

        var environment = ProcessInfo.processInfo.environment
        environment["IC_LMSTUDIO_BASE_URL"] = endpoint
        environment["IC_LMSTUDIO_MODEL"] = configuration.model.rawValue
        environment["IC_LMSTUDIO_BACKEND"] = configuration.api.rawValue
        // Native Qwen 9B uses the configured local template with thinking disabled.
        environment["IC_DISABLE_THINKING"] = configuration.model == .qwen9B && configuration.api == .native ? "0" : "1"
        return Self(executable: launcher.executable, arguments: arguments, directory: repo, environment: environment)
    }

    static func launcher(_ explicit: URL?, in project: URL?) throws -> (executable: URL, arguments: [String]) {
        let home = FileManager.default.homeDirectoryForCurrentUser
        let candidates = [project?.appending(path: ".venv/bin/python"),
                          URL(fileURLWithPath: "/opt/homebrew/bin/uv"), URL(fileURLWithPath: "/usr/local/bin/uv"),
                          home.appending(path: ".local/bin/uv"), home.appending(path: ".cargo/bin/uv")]
        func isExecutable(_ url: URL) -> Bool {
            SessionConfiguration.localFile(url) && url.isRegularFile && FileManager.default.isExecutableFile(atPath: url.path)
        }
        guard let executable = explicit ?? candidates.compactMap({ $0 }).first(where: isExecutable),
              isExecutable(executable) else { throw BackendLaunchError.missingLauncher }
        let arguments: [String]
        switch executable.lastPathComponent {
        case "uv": arguments = ["run", "--no-sync", "interview-copilot"]
        case "interview-copilot": arguments = []
        case let name where name.hasPrefix("python"):
            arguments = ["-c", "from interview_copilot import main; main()"]
        default: throw BackendLaunchError.unsupportedLauncher
        }
        return (executable, arguments)
    }

    static func captureBinary(in project: URL) throws -> URL {
        let binary = project.appending(path: "swift-capture/.build/debug/swift-capture")
        guard binary.isRegularFile, FileManager.default.isExecutableFile(atPath: binary.path) else {
            throw BackendLaunchError.missingCapture
        }
        return binary
    }

    static func project(_ explicit: URL?, home: URL, bundle: URL) throws -> URL {
        func isProject(_ url: URL) -> Bool {
            let profiles = url.appending(path: "knowledge/profiles")
            var isDirectory: ObjCBool = false
            return SessionConfiguration.localFile(url)
                && url.appending(path: "pyproject.toml").isReadableLocalFile
                && url.appending(path: "swift-capture/Package.swift").isReadableLocalFile
                && FileManager.default.fileExists(atPath: profiles.path, isDirectory: &isDirectory)
                && isDirectory.boolValue && FileManager.default.isReadableFile(atPath: profiles.path)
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

public enum BackendLaunchError: LocalizedError, Equatable {
    case missingProject, missingLauncher, unsupportedLauncher, missingCapture, invalidEndpoint, missingCandidate
    case invalidSilenceInterval, unreadableCandidate, unreadableJobDescription
    case exited(Int32)
    case commandUnavailable, outputClosed

    public var errorDescription: String? {
        switch self {
        case .missingProject: "Choose the Interview Copilot project folder in the sidebar."
        case .missingLauncher: "Run uv sync in the project or select an executable Python, uv, or interview-copilot launcher."
        case .unsupportedLauncher: "Select a Python, uv, or interview-copilot executable."
        case .missingCapture: "Build the capture CLI with swift build --package-path swift-capture."
        case .invalidEndpoint: "Use a local LM Studio HTTP URL, for example http://127.0.0.1:1234/v1."
        case .missingCandidate: "Select a candidate profile before adding a job description."
        case .invalidSilenceInterval: "Enter a silence interval greater than zero milliseconds."
        case .unreadableCandidate: "Choose an accessible candidate TOML file or clear the saved selection."
        case .unreadableJobDescription: "Choose an accessible job description file or clear the saved selection."
        case .exited: "The Python backend stopped unexpectedly. Start a new practice session."
        case .commandUnavailable: "The backend is no longer accepting commands."
        case .outputClosed: "The Python backend closed its event stream before ending the session. Start a new practice session."
        }
    }
}

extension URL {
    var isRegularFile: Bool {
        (try? resolvingSymlinksInPath().resourceValues(forKeys: [.isRegularFileKey]).isRegularFile) == true
    }

    var isReadableLocalFile: Bool {
        SessionConfiguration.localFile(self) && isRegularFile && FileManager.default.isReadableFile(atPath: path)
    }
}
