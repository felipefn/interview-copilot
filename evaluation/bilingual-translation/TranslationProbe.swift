import Foundation
@preconcurrency import Translation

@main
struct TranslationProbe {
    @MainActor static func main() async {
        let service = AppleLocalTranslationService()
        let status = await service.availability(for: .brazilianPortuguese)
        let availability: LanguageAvailability
        if #available(macOS 26.4, *) {
            availability = LanguageAvailability(preferredStrategy: .lowLatency)
        } else {
            availability = LanguageAvailability()
        }
        let portuguese = await availability.supportedLanguages
            .filter { $0.languageCode?.identifier == "pt" }
            .map { ["identifier": $0.maximalIdentifier, "region": $0.region?.identifier ?? ""] }
        write(["event": "availability", "status": String(describing: status), "portuguese": portuguese])
        guard status == .installed else { exit(EXIT_FAILURE) }

        let examples = [
            ("fundamental-question", "What is a database index?"),
            ("advanced-question", "How would you keep a payment retry idempotent and recover from a timeout?"),
            ("natural-answer", "A database index helps the engine find matching rows without scanning the whole table. It speeds up lookups but adds work to writes."),
            ("talking-points", "- **Check the request** before retrying.\n- **Preserve the key** across attempts.\n- **Return the prior result** when possible."),
            ("behavioral-answer", "I asked each teammate to explain their concern. We agreed on a small experiment and reviewed its results together."),
            ("technical-literals", "Call `sendRequest` with URLSession. Read https://example.test/guide first.\n\n```swift\nlet task = URLSession.shared.dataTask(with: request)\n```")
        ]
        for (id, source) in examples {
            do {
                let start = ContinuousClock.now
                let document = TranslationDocument(source)
                let translated = try await service.translate(document.segments, to: .brazilianPortuguese)
                let output = try document.render(translated)
                let time = start.duration(to: .now).components
                let ms = Double(time.seconds) * 1_000 + Double(time.attoseconds) / 1e15
                guard output != source else { throw LocalTranslationError.invalidResult }
                if id == "technical-literals" {
                    guard output.contains("`sendRequest`"), output.contains("https://example.test/guide"),
                          output.contains("let task = URLSession.shared.dataTask(with: request)") else {
                        throw LocalTranslationError.invalidResult
                    }
                }
                write(["event": "example", "input": source, "output": output, "name": id, "elapsed_ms": ms])
            } catch {
                let detail = error as NSError
                write(["event": "failure", "name": id, "domain": detail.domain, "code": detail.code])
                exit(EXIT_FAILURE)
            }
        }
    }

    private static func write(_ value: [String: Any]) {
        guard var data = try? JSONSerialization.data(withJSONObject: value, options: [.sortedKeys]) else { return }
        data.append(10)
        FileHandle.standardOutput.write(data)
    }
}
