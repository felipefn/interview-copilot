import Foundation

/// Separates prose from formatting and literal technical content before translation.
struct TranslationDocument: Sendable {
    private enum Piece: Sendable {
        case literal(String)
        case prose(Int)
    }

    private static let protected = try! NSRegularExpression(
        pattern: #"(`+)[^`\r\n]+\1|https?://(?:[^\s<>()\[\]]|\([^\s<>()\[\]]*\))+|\]\((?:[^()\r\n]|\([^()\r\n]*\))*\)|[*_~]{1,3}|\[|\]|(?<![\w-])--[a-z][a-z0-9-]*\b|\b(?:[A-Z]{2,}[A-Za-z0-9]*|[A-Za-z][A-Za-z0-9]*(?:\.[A-Za-z0-9_]+)+|[A-Za-z0-9]+(?:_[A-Za-z0-9]+)+|[a-z][a-z0-9]*[A-Z][A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*|async|await|Flutter|Dart|Swift|Kotlin|Riverpod|Cubit|SwiftUI|PostgreSQL|UIKit|[Oo]ffline-first)\b"#
    )
    private static let prefix = try! NSRegularExpression(pattern: #"^\s*(?:(?:#{1,6}|>|[-+*]|[0-9]+[.)])\s+)?"#)

    private(set) var segments: [String] = []
    private var pieces: [Piece] = []

    init(_ text: String) {
        var lineStart = text.startIndex
        var fence: (marker: Character, count: Int)?
        for index in text.indices where text[index].isNewline {
            appendLine(String(text[lineStart..<index]), fence: &fence)
            pieces.append(.literal(String(text[index])))
            lineStart = text.index(after: index)
        }
        appendLine(String(text[lineStart...]), fence: &fence)
    }

    private mutating func appendLine(_ line: String, fence: inout (marker: Character, count: Int)?) {
        let trimmed = line.trimmingCharacters(in: .whitespaces)
        if let open = fence {
            pieces.append(.literal(line))
            if trimmed.prefix(while: { $0 == open.marker }).count >= open.count,
               trimmed.drop(while: { $0 == open.marker }).trimmingCharacters(in: .whitespaces).isEmpty {
                fence = nil
            }
            return
        }
        if let marker = trimmed.first, marker == "`" || marker == "~" {
            let count = trimmed.prefix(while: { $0 == marker }).count
            if count >= 3 {
                fence = (marker, count)
                pieces.append(.literal(line))
                return
            }
        }
        if line.hasPrefix("    ") || line.hasPrefix("\t") {
            pieces.append(.literal(line))
            return
        }

        let range = NSRange(line.startIndex..<line.endIndex, in: line)
        let prefixRange = Self.prefix.firstMatch(in: line, range: range).flatMap { Range($0.range, in: line) }
        var start = line.startIndex
        if let prefixRange, !prefixRange.isEmpty {
            pieces.append(.literal(String(line[prefixRange])))
            start = prefixRange.upperBound
        }
        let body = NSRange(start..<line.endIndex, in: line)
        for token in Self.protected.matches(in: line, range: body) {
            guard let protectedRange = Range(token.range, in: line) else { continue }
            appendProse(line[start..<protectedRange.lowerBound])
            pieces.append(.literal(String(line[protectedRange])))
            start = protectedRange.upperBound
        }
        appendProse(line[start...])
    }

    private mutating func appendProse(_ text: Substring) {
        guard let first = text.firstIndex(where: { !$0.isWhitespace }),
              let last = text.lastIndex(where: { !$0.isWhitespace }),
              text.contains(where: \.isLetter) else {
            pieces.append(.literal(String(text)))
            return
        }
        pieces.append(.literal(String(text[..<first])))
        pieces.append(.prose(segments.count))
        segments.append(String(text[first...last]))
        pieces.append(.literal(String(text[text.index(after: last)...])))
    }

    func render(_ translated: [String]) throws -> String {
        guard translated.count == segments.count,
              translated.allSatisfy({ !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }) else {
            throw LocalTranslationError.invalidResult
        }
        return pieces.map { piece in
            switch piece {
            case .literal(let text): text
            case .prose(let index):
                Self.matchingCase(of: segments[index], translated[index].split(whereSeparator: \.isNewline)
                    .map { $0.trimmingCharacters(in: .whitespaces) }.joined(separator: " "))
            }
        }.joined()
    }

    /// A fragment cut mid-sentence by a protected term is translated as if it opened a sentence
    /// ("Flutter E Kotlin"); keep the source's lowercase start. Acronyms such as "API" stay as they are.
    static func matchingCase(of source: String, _ translation: String) -> String {
        // The fragment may open with punctuation (", O que torna"), so look at the first letter.
        guard let sourceFirst = source.first(where: \.isLetter), sourceFirst.isLowercase,
              let index = translation.firstIndex(where: \.isLetter), translation[index].isUppercase else { return translation }
        let word = translation[index...].prefix(while: \.isLetter)
        // Acronyms ("API") and reordered proper nouns ("native Kotlin" -> "Kotlin nativo") keep their capital.
        guard word.dropFirst().first.map({ !$0.isUppercase }) ?? true, !source.contains(String(word)) else { return translation }
        return translation[..<index] + translation[index].lowercased() + translation[translation.index(after: index)...]
    }
}
