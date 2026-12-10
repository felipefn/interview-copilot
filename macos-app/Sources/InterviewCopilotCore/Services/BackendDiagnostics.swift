import Foundation

public enum BackendDiagnostic: Equatable, Sendable {
    case modelLoaded, modelAvailable, modelUnloaded, modelMissing, authenticationRequired
    case unreachable, unexpectedResponse, httpError(Int), configurationIssue(String)

    public var isReady: Bool { self == .modelLoaded || self == .modelAvailable }

    public var message: String {
        switch self {
        case .modelLoaded: "LM Studio is responding and the selected model is loaded."
        case .modelAvailable: "LM Studio lists the selected model through the OpenAI-compatible API."
        case .modelUnloaded: "LM Studio has the selected model. Load it in LM Studio before the session if needed."
        case .modelMissing: "The selected model is missing from this API’s catalog. Check the model and loading settings in LM Studio."
        case .authenticationRequired: "LM Studio denied access. Check the app’s IC_LMSTUDIO_API_KEY environment variable."
        case .unreachable: "Could not connect to LM Studio. Start its local server and check the URL."
        case .unexpectedResponse: "The server returned an invalid model catalog. Check the API type and LM Studio version."
        case .httpError(let code): "LM Studio’s model endpoint returned HTTP \(code). Check the API selection and server."
        case .configurationIssue(let message): message
        }
    }
}

@MainActor
enum BackendDiagnostics {
    static func check(_ configuration: SessionConfiguration) async -> BackendDiagnostic {
        let transport = URLSessionConfiguration.ephemeral
        transport.timeoutIntervalForResource = 6
        let session = URLSession(configuration: transport, delegate: LocalRequestDelegate(), delegateQueue: nil)
        defer { session.invalidateAndCancel() }
        return await check(configuration) { try await session.data(for: $0) }
    }

    static func check(
        _ configuration: SessionConfiguration,
        load: (URLRequest) async throws -> (Data, URLResponse)
    ) async -> BackendDiagnostic {
        let launch: BackendLaunch
        do {
            launch = try BackendLaunch.resolve(configuration)
        } catch {
            return .configurationIssue(error.localizedDescription)
        }
        guard let endpoint = launch.environment["IC_LMSTUDIO_BASE_URL"],
              var url = URLComponents(string: endpoint) else { return .unexpectedResponse }
        url.path = configuration.api == .native ? "/api/v1/models" : "/v1/models"
        guard let catalog = url.url else { return .unexpectedResponse }
        var request = URLRequest(url: catalog, cachePolicy: .reloadIgnoringLocalCacheData, timeoutInterval: 4)
        let key = launch.environment["IC_LMSTUDIO_API_KEY"]?.trimmingCharacters(in: .whitespacesAndNewlines)
        request.setValue("Bearer \(key.flatMap { $0.isEmpty ? nil : $0 } ?? "lm-studio")",
                         forHTTPHeaderField: "Authorization")
        do {
            let (data, response) = try await load(request)
            guard let http = response as? HTTPURLResponse else { return .unexpectedResponse }
            switch http.statusCode {
            case 401, 403: return .authenticationRequired
            case 200: return result(data, model: configuration.model.rawValue, api: configuration.api)
            default: return .httpError(http.statusCode)
            }
        } catch {
            return .unreachable
        }
    }

    private struct OpenAICatalog: Decodable {
        struct Model: Decodable { let id: String }
        let data: [Model]
    }

    private struct NativeCatalog: Decodable {
        struct Model: Decodable {
            let key: String
            let loadedInstances: [OpenAICatalog.Model]
        }
        let models: [Model]
    }

    private static func result(_ data: Data, model: String, api: SessionConfiguration.API) -> BackendDiagnostic {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        switch api {
        case .native:
            guard let catalog = try? decoder.decode(NativeCatalog.self, from: data) else { return .unexpectedResponse }
            if catalog.models.contains(where: { entry in
                entry.loadedInstances.contains { $0.id == model || entry.key == model }
            }) { return .modelLoaded }
            return catalog.models.contains { $0.key == model } ? .modelUnloaded : .modelMissing
        case .openai:
            guard let catalog = try? decoder.decode(OpenAICatalog.self, from: data) else { return .unexpectedResponse }
            return catalog.data.contains { $0.id == model } ? .modelAvailable : .modelMissing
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
