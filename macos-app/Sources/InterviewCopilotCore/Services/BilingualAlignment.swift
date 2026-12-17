import Foundation
import NaturalLanguage

public struct BilingualPair: Hashable, Sendable {
    public let english: String
    public let translation: String
}

/// Pairs an answer with its translation for interleaved reading: paragraphs, then sentences.
public enum BilingualAlignment {
    /// One array per paragraph. TranslationDocument keeps line breaks, so lines align one to one.
    /// Sentences pair only when both sides split into the same count; otherwise the paragraph stays whole.
    public static func paragraphs(english: String, translation: String) -> [[BilingualPair]] {
        let source = lines(english), target = lines(translation)
        guard source.count == target.count else {
            return [[BilingualPair(english: english.trimmed, translation: translation.trimmed)]]
        }
        return zip(source, target).map { english, translation in
            let left = sentences(english), right = sentences(translation)
            guard left.count == right.count, left.count > 1 else {
                return [BilingualPair(english: english, translation: translation)]
            }
            return zip(left, right).map { BilingualPair(english: $0, translation: $1) }
        }
    }

    private static func lines(_ text: String) -> [String] {
        text.split(whereSeparator: \.isNewline).map { String($0).trimmed }.filter { !$0.isEmpty }
    }

    private static func sentences(_ text: String) -> [String] {
        let tokenizer = NLTokenizer(unit: .sentence)
        tokenizer.string = text
        return tokenizer.tokens(for: text.startIndex..<text.endIndex).map { String(text[$0]).trimmed }.filter { !$0.isEmpty }
    }
}

private extension String {
    var trimmed: String { trimmingCharacters(in: .whitespacesAndNewlines) }
}
