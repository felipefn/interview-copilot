import Foundation

/// A scripted session for previewing the interface without audio or LM Studio.
@MainActor
public final class DemoBackendClient: BackendClient {
    private let sessionId = UUID().uuidString
    private var sequence = 0
    private var generationNumber = 0
    private var configuration = SessionConfiguration()
    private var output: AsyncThrowingStream<BackendMessage, any Error>.Continuation?
    private var preparation: Task<Void, Never>?
    private var generation: Task<Void, Never>?
    private var currentAnswer: (id: String, requestId: String?)?

    public init() {}

    public func launch(_ configuration: SessionConfiguration) throws -> AsyncThrowingStream<BackendMessage, any Error> {
        self.configuration = configuration
        let (stream, continuation) = AsyncThrowingStream<BackendMessage, any Error>.makeStream()
        output = continuation
        emit(.ready)
        return stream
    }

    public func send(_ command: BackendCommand) throws {
        switch command.type {
        case .start:
            emit(.starting, request: command.requestId)
            preparation = Task { [weak self] in
                guard let self else { return }
                do {
                    try await Task.sleep(for: .milliseconds(500))
                    emit(.started(.init(profile: configuration.profile.rawValue, model: configuration.model.rawValue,
                                        strategy: configuration.rag ? "bm25" : "disabled", autoQuestion: configuration.autoQuestion)),
                         request: command.requestId)
                    emit(.partial(.init(text: "How do you test git re bass", timestampMs: 1200, final: false)), segment: "1")
                    try await Task.sleep(for: .milliseconds(700))
                    let text = "How do you test git re bass in a shared workflow?"
                    emit(.final(.init(text: text, timestampMs: 1200, final: true)), segment: "1")
                    if configuration.autoQuestion {
                        emit(.detected(.init(text: text, kind: "direct question", reason: "Scripted demonstration",
                                             segmentIds: ["1"], deferred: false)), segment: "1")
                        suggest(request: nil)
                    }
                } catch is CancellationError {}
                catch { output?.finish(throwing: error) }
            }
        case .request:
            suggest(request: command.requestId)
        case .regenerate:
            emit(.failure(.init(code: "regeneration_unavailable", message: "Regeneration requires a local backend session.", fatal: false)),
                 request: command.requestId)
        case .cancel:
            cancel(reason: "requested", commandId: command.requestId)
        case .stop:
            stop(request: command.requestId)
        }
    }

    public func shutdown() async { stop(request: nil) }

    private func suggest(request: String?) {
        guard currentAnswer == nil else { return }
        generationNumber += 1
        let id = "g\(generationNumber)"
        currentAnswer = (id, request)
        emit(.answerStarted(.init(origin: request == nil ? "automatic" : "manual", segmentIds: ["1"])),
             request: request, generation: id, segment: "1")
        emit(.normalized("How do you test Git rebase in a shared workflow?"),
             request: request, generation: id, segment: "1", intents: ["implementation"])
        let sources: [BackendEvent.Source] = configuration.rag ? [
            .init(chunkId: "demo-git", title: "Git Merge, Rebase, and Branching Strategies",
                  section: "Rebase and history rewriting", category: "shared", used: true),
        ] : []
        emit(.retrieval(.init(strategy: configuration.rag ? "bm25" : "disabled", fallback: false,
                              chunksRetrieved: sources.count, chunksUsed: sources.count,
                              professionalRecordsRetrieved: 0, professionalRecordsUsed: 0, sources: sources)),
             request: request, generation: id)
        generation = Task { [weak self] in
            guard let self else { return }
            do {
                for part in ["I would start with a disposable branch ", "and create conflicting changes on both branches. ",
                             "After rebasing, I would inspect the rewritten history and run the test suite. ",
                             "For shared branches, I would coordinate with the team before rewriting published commits."] {
                    try await Task.sleep(for: .milliseconds(400))
                    emit(.delta(part), request: request, generation: id)
                }
                emit(.metrics(.init(technicalRetrievalMs: configuration.rag ? 2 : nil, professionalRetrievalMs: nil,
                                    contextMs: 8, firstVisibleMs: 400, generationMs: 1600,
                                    endToEndMs: 1610, questionUnderstandingMs: 1)), request: request, generation: id)
                emit(.completed, request: request, generation: id)
                currentAnswer = nil
            } catch is CancellationError {}
            catch { output?.finish(throwing: error) }
        }
    }

    private func cancel(reason: String, commandId: String?) {
        generation?.cancel()
        if let answer = currentAnswer {
            emit(.cancelled(reason: reason, requestId: commandId), request: answer.requestId, generation: answer.id)
            currentAnswer = nil
        }
    }

    private func stop(request: String?) {
        guard output != nil else { return }
        preparation?.cancel()
        cancel(reason: "session_stopped", commandId: nil)
        emit(.stopped(reason: "requested"), request: request)
        output?.finish()
        output = nil
    }

    private func emit(_ payload: BackendEvent.Payload, request: String? = nil, generation: String? = nil,
                      segment: String? = nil, intents: [String]? = nil) {
        sequence += 1
        output?.yield(.event(BackendEvent(sessionId: sessionId, seq: sequence, requestId: request,
                                       generationId: generation, segmentId: segment, questionIntents: intents, payload: payload)))
    }
}
