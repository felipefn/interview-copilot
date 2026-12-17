import Foundation
import Testing
@testable import InterviewCopilotCore

@MainActor
final class FixtureTranslator: LocalTranslationService {
    var resources: TranslationAvailability = .installed
    var manual = false
    var calls: [[String]] = []
    var cancellations = 0
    var failure: LocalTranslationError?
    private var continuation: CheckedContinuation<[String], any Error>?

    func availability(for target: TranslationTarget) async -> TranslationAvailability { resources }

    func translate(_ segments: [String], to target: TranslationTarget) async throws -> [String] {
        calls.append(segments)
        if let failure { throw failure }
        if manual {
            return try await withCheckedThrowingContinuation { continuation = $0 }
        }
        return segments.map { "Tradução de teste: " + $0 }
    }

    // Leave a cancelled call suspended so tests can deliver a late reply on purpose.
    func cancel() { cancellations += 1 }

    func deliver(_ text: String) {
        let reply = continuation
        continuation = nil
        reply?.resume(returning: calls.last?.map { _ in text } ?? [])
    }
}

@Test func preservesFormattingCodeURLsAndTechnicalIdentifiers() throws {
    let source = """
        # Design notes

        1. Call `dispatch_queue` after awaiting URLSession and visit https://example.test/guide.
        - Use **cancellation** with async and await.
        - See [the guide](https://example.test/a_(b)) for HTTP and send_message.

        ```swift
        let request = URLRequest(url: endpoint)
        ```

            let indented = 42
        """
    let document = TranslationDocument(source)
    let protected = ["dispatch_queue", "URLSession", "https://example.test", "async", "await",
                     "HTTP", "send_message", "URLRequest", "let indented"]
    #expect(document.segments.allSatisfy { segment in
        protected.allSatisfy { token in !segment.contains(token) || (token == "await" && segment.contains("awaiting")) }
    })
    let output = try document.render(document.segments.map { "PT(" + $0 + ")" })
    #expect(output.hasPrefix("# PT(Design notes)\n\n1. "))
    #expect(output.contains("**PT(cancellation)**"))
    #expect(output.contains("[PT(the guide)](https://example.test/a_(b))"))
    #expect(output.contains("```swift\nlet request = URLRequest(url: endpoint)\n```"))
    #expect(output.contains("\n    let indented = 42"))
    #expect(output.contains("https://example.test/guide."))
    #expect(throws: LocalTranslationError.invalidResult) { try document.render([]) }
}

@Test @MainActor func limitsTranslationQueueAndPrioritizesExplicitWork() async throws {
    let service = FixtureTranslator()
    service.manual = true
    let queue = LiveTranslationQueue(service: service)
    func key(_ n: Int, part: TranslationPart = .answer) -> LiveTranslationQueue.Key {
        .init(session: "session", question: "q", generation: "g\(n)", part: part, target: .brazilianPortuguese)
    }
    queue.enqueue(key(0), source: "First answer", selected: false)
    try await waitUntil("first request") { service.calls.count == 1 }
    for n in 1...25 { queue.enqueue(key(n), source: "Background answer \(n)", selected: false) }
    queue.enqueue(key(26, part: .question), source: "Current question", selected: true)
    queue.enqueue(key(27), source: "Explicit answer", selected: true, retry: true)
    let queued = (1...27).filter { queue.state(for: key($0, part: $0 == 26 ? .question : .answer)) == .queued }
    #expect(queued.count == 12)
    service.deliver("First response")
    try await waitUntil("explicit work chosen") { service.calls.count == 2 }
    #expect(service.calls.last == ["Explicit answer"])
    service.deliver("Explicit result")
    try await waitUntil("current question chosen") { service.calls.count == 3 }
    #expect(service.calls.last == ["Current question"])
    queue.reset()
    service.deliver("Late question")
    #expect(queue.state(for: key(26, part: .question)) == .idle)
    #expect(service.cancellations == 1)
}

@Test @MainActor func discardsDelayedResponsesAcrossRestartAndContentRevisions() async throws {
    let service = FixtureTranslator()
    service.manual = true
    let queue = LiveTranslationQueue(service: service)
    func key(_ session: String) -> LiveTranslationQueue.Key {
        .init(session: session, question: "q", generation: "g", part: .question, target: .brazilianPortuguese)
    }
    queue.enqueue(key("old"), source: "Previous session", selected: true)
    try await waitUntil("previous operation") { service.calls.count == 1 }
    queue.reset()
    queue.enqueue(key("new"), source: "New session draft", selected: true)
    #expect(service.calls.count == 1)
    service.deliver("Discard this result")
    try await waitUntil("new session operation") { service.calls.count == 2 }
    queue.enqueue(key("new"), source: "New session correction", selected: true)
    service.deliver("Discard the revised result")
    try await waitUntil("corrected operation") { service.calls.count == 3 }
    #expect(queue.state(for: key("old")) == .idle)
    service.deliver("Correct result")
    try await waitUntil("correct result only") { queue.state(for: key("new")).text == "Correct result" }
    queue.enqueue(key("new"), source: "New session correction", selected: true, retry: true)
    #expect(service.calls.count == 3 && service.cancellations == 2)
}

@Test @MainActor func reportsMissingResourcesAndRetriesWithoutReusingFailedOutput() async throws {
    let service = FixtureTranslator()
    service.resources = .needsDownload
    let queue = LiveTranslationQueue(service: service)
    let key = LiveTranslationQueue.Key(session: "practice", question: "q", generation: "g", part: .question,
                                        target: .brazilianPortuguese)
    queue.enqueue(key, source: "Retry me", selected: true)
    try await waitUntil("missing resources") { queue.state(for: key) == .failed(.resourcesUnavailable) }
    #expect(service.calls.isEmpty)
    service.resources = .installed
    service.failure = .invalidResult
    queue.enqueue(key, source: "Retry me", selected: true, retry: true)
    try await waitUntil("translation failed") { queue.state(for: key) == .failed(.invalidResult) }
    service.failure = nil
    queue.enqueue(key, source: "Retry me", selected: true, retry: true)
    try await waitUntil("translation recovered") { queue.state(for: key).text != nil }
    #expect(service.calls == [["Retry me"], ["Retry me"]])
}

@Test func alignsAnswerAndTranslationBySentenceWithParagraphFallback() {
    let english = "I lead mobile teams. I enjoy mentoring.\n\nI moved to Flutter in 2020!"
    let portuguese = "Eu lidero times mobile. Gosto de mentorar.\n\nMigrei para Flutter em 2020!"
    let paragraphs = BilingualAlignment.paragraphs(english: english, translation: portuguese)
    #expect(paragraphs.count == 2)
    #expect(paragraphs[0] == [BilingualPair(english: "I lead mobile teams.", translation: "Eu lidero times mobile."),
                              BilingualPair(english: "I enjoy mentoring.", translation: "Gosto de mentorar.")])
    #expect(paragraphs[1] == [BilingualPair(english: "I moved to Flutter in 2020!", translation: "Migrei para Flutter em 2020!")])
    // A translation that merges sentences keeps the paragraph whole instead of mispairing.
    let merged = BilingualAlignment.paragraphs(english: "One. Two.", translation: "Um e dois.")
    #expect(merged == [[BilingualPair(english: "One. Two.", translation: "Um e dois.")]])
    // Mismatched line structure falls back to a single block.
    #expect(BilingualAlignment.paragraphs(english: "A.\nB.", translation: "A.").count == 1)
}

@Test func translatedFragmentsKeepTheSourceLowercaseStart() throws {
    #expect(TranslationDocument.matchingCase(of: "and native Kotlin or", "E Kotlin nativo ou") == "e Kotlin nativo ou")
    #expect(TranslationDocument.matchingCase(of: "and native Kotlin or", "Kotlin nativo ou") == "Kotlin nativo ou")
    #expect(TranslationDocument.matchingCase(of: "or", "Ou") == "ou")
    #expect(TranslationDocument.matchingCase(of: ", which makes it easier", ", O que torna mais fácil") == ", o que torna mais fácil")
    #expect(TranslationDocument.matchingCase(of: "I build apps.", "Eu crio apps.") == "Eu crio apps.")
    #expect(TranslationDocument.matchingCase(of: "the api layer", "API camada") == "API camada")
    let document = TranslationDocument("I build offline-first apps with Flutter and Dart.")
    #expect(!document.segments.joined().contains("offline-first"))
}
