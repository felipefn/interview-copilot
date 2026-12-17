import Foundation
import PDFKit

public struct CVDocument: Sendable {
    public let pages: [String]
    public let source: ProfileRecord.Source

    public init(text: String) throws {
        guard text.utf8.count <= CVImport.maximumTextBytes else { throw CVImport.Failure.tooLarge }
        guard !text.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { throw CVImport.Failure.noText }
        pages = [text]
        source = .text
    }

    fileprivate init(pages: [String], source: ProfileRecord.Source) {
        self.pages = pages
        self.source = source
    }
}

public enum CVImport {
    public enum Failure: LocalizedError {
        case unreadable, invalidPDF, protectedPDF, noText, tooLarge

        public var errorDescription: String? {
            switch self {
            case .unreadable: "The selected file could not be read. Choose an accessible local PDF or UTF-8 text file."
            case .invalidPDF: "This file could not be opened as a PDF."
            case .protectedPDF: "This PDF restricts access or text extraction. Choose an unlocked copy or paste the text."
            case .noText: "No extractable text was found. Scanned PDFs require OCR. Paste the résumé text to continue."
            case .tooLarge: "Choose a PDF of up to 100 pages and 32 MiB, or résumé text of up to 512 KiB."
            }
        }
    }

    static let maximumTextBytes = 512 * 1024

    @concurrent public static func read(_ url: URL, pdf: Bool) async throws -> CVDocument {
        guard SessionConfiguration.localFile(url) else { throw Failure.unreadable }
        let scope = url.startAccessingSecurityScopedResource()
        defer { if scope { url.stopAccessingSecurityScopedResource() } }
        guard let values = try? url.resourceValues(forKeys: [.isRegularFileKey, .fileSizeKey]),
              values.isRegularFile == true, let size = values.fileSize else { throw Failure.unreadable }
        guard size <= (pdf ? 32 * 1024 * 1024 : maximumTextBytes) else { throw Failure.tooLarge }
        guard pdf else {
            guard let data = try? Data(contentsOf: url), let text = String(data: data, encoding: .utf8) else {
                throw Failure.unreadable
            }
            return try CVDocument(text: text)
        }

        guard let document = PDFDocument(url: url) else { throw Failure.invalidPDF }
        guard !document.isLocked, document.allowsCopying else { throw Failure.protectedPDF }
        guard document.pageCount > 0 else { throw Failure.invalidPDF }
        guard document.pageCount <= 100 else { throw Failure.tooLarge }
        var pages: [String] = []
        var bytes = 0
        for index in 0..<document.pageCount {
            try Task.checkCancellation()
            let text = document.page(at: index)?.string ?? ""
            bytes += text.utf8.count
            guard bytes <= maximumTextBytes else { throw Failure.tooLarge }
            pages.append(text)
        }
        guard pages.contains(where: { !$0.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty }) else {
            throw Failure.noText
        }
        return CVDocument(pages: pages, source: .pdf)
    }

    @concurrent public static func suggestions(from document: CVDocument) async -> [ProfileRecord] {
        var records: [ProfileRecord] = []
        var kind: ProfileRecord.Kind?
        for (pageIndex, page) in document.pages.enumerated() {
            if Task.isCancelled { return [] }
            var block: [String] = []
            // Set when a "Role — Company • …" line or a date line shapes the open experience block.
            var header: ExperienceHeader?
            var period: String?

            func finishBlock() {
                defer { header = nil; period = nil }
                guard !block.isEmpty else { return }
                let excerpt = block.joined(separator: "\n")
                var record = ProfileRecord(kind: kind, source: document.source)
                record.excerpt = excerpt
                record.page = document.source == .pdf ? pageIndex + 1 : nil
                let lines = block.map { $0.trimmingCharacters(in: .whitespaces) }
                var narrative: [String] = []
                if let header {
                    record.role = header.role
                    record.organization = header.organization
                }
                if let period { record.period = period }
                for (index, line) in lines.enumerated() {
                    if index == 0, let header {
                        if !header.rest.isEmpty { narrative.append(header.rest) }
                        continue
                    }
                    if line == period { continue }
                    let parts = line.split(separator: ":", maxSplits: 1).map { $0.trimmingCharacters(in: .whitespaces) }
                    guard parts.count == 2, !parts[1].isEmpty else {
                        narrative.append(line)
                        continue
                    }
                    let value = parts[1]
                    switch key(parts[0]) {
                    case "company", "employer", "empresa":
                        if kind == .experience && record.organization.isEmpty { record.organization = value } else { narrative.append(line) }
                    case "role", "position", "cargo":
                        if kind == .experience && record.role.isEmpty { record.role = value } else { narrative.append(line) }
                    case "period", "dates", "periodo":
                        if record.period.isEmpty { record.period = value } else { narrative.append(line) }
                    case "technologies", "skills", "tecnologias", "competencias":
                        record.skills += value.split(whereSeparator: { $0 == "," || $0 == ";" })
                            .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
                    case "result", "results", "resultado", "resultados":
                        if kind == .experience || kind == .personalProject { record.results.append(value) }
                        else { narrative.append(line) }
                    default:
                        narrative.append(line)
                    }
                }
                record.title = record.role.isEmpty ? (narrative.first ?? lines[0]) : record.role
                record.details = narrative.count > 1 && record.title == narrative.first
                    ? narrative.dropFirst().joined(separator: "\n") : narrative.joined(separator: "\n")
                if record.details.isEmpty { record.details = excerpt }
                records.append(record)
                block.removeAll()
            }

            // Preserve a separate verbatim preview. Excerpts keep source lines in order.
            for line in page.replacingOccurrences(of: "\r\n", with: "\n").components(separatedBy: "\n") {
                let trimmed = line.trimmingCharacters(in: .whitespacesAndNewlines)
                if let heading = section(line) {
                    finishBlock()
                    kind = heading
                } else if summaryHeadings.contains(key(line)) {
                    finishBlock()
                    kind = nil
                } else if trimmed.isEmpty {
                    finishBlock()
                } else if kind == nil || kind == .experience, let entry = ExperienceHeader(trimmed, inExperience: kind == .experience) {
                    // PDFs often lose blank lines, so each "Role — Company" line starts its own experience.
                    finishBlock()
                    kind = .experience
                    header = entry
                    block.append(line)
                } else if kind == .experience, isDateRange(trimmed) {
                    if !block.isEmpty && period == nil {
                        period = trimmed
                        block.append(line)
                        finishBlock()
                    } else if let last = records.indices.last, records[last].kind == .experience {
                        // A second date for the same entry usually belongs to a merged PDF column; keep it visible.
                        records[last].details += "\n" + trimmed
                        records[last].excerpt += "\n" + line
                    }
                } else if kind == .professionalSkill || kind == .learning {
                    block.append(line)
                    finishBlock()
                } else {
                    block.append(line)
                }
            }
            finishBlock()
        }
        return records
    }

    private static let summaryHeadings: Set<String> = ["summary", "professional summary", "about me", "resumo", "resumo profissional"]

    private static let dateRange = try! NSRegularExpression(
        pattern: #"^(?:[a-zç]{3,9}\.?\s+)?\d{4}\s*[–—·-]\s*(?:(?:[a-zç]{3,9}\.?\s+)?\d{4}|present|current|now|atual|o momento)$"#,
        options: .caseInsensitive
    )

    static func isDateRange(_ line: String) -> Bool {
        dateRange.firstMatch(in: line, range: NSRange(line.startIndex..., in: line)) != nil
    }

    private static func key(_ value: String) -> String {
        value.trimmingCharacters(in: CharacterSet.whitespacesAndNewlines.union(CharacterSet(charactersIn: ":#")))
            .folding(options: [.diacriticInsensitive, .caseInsensitive], locale: Locale(identifier: "en_US_POSIX"))
            .trimmingCharacters(in: .whitespaces)
    }

    private static func section(_ line: String) -> ProfileRecord.Kind? {
        switch key(line) {
        case "experience", "work experience", "professional experience", "employment", "experiencia", "experiencia profissional":
            .experience
        case "personal projects", "side projects", "projetos pessoais": .personalProject
        case "skills", "technical skills", "competencias", "habilidades": .professionalSkill
        case "learning", "currently learning", "em aprendizado", "aprendizado", "em estudo": .learning
        case "education", "academic background", "formacao", "formacao academica", "educacao": .education
        default: nil
        }
    }
}

/// "Software Engineer — Acme — Remote • Built…" or "Acme — Mobile Developer • Built…".
struct ExperienceHeader: Equatable {
    let role: String
    let organization: String
    let rest: String

    private static let roleWords = try! NSRegularExpression(
        pattern: #"\b(?:engineer|developer|desenvolvedora?|engenheir[oa]|programmer|architect|arquitet[oa]|manager|gerente|lead|analyst|analista|designer|consultant|consultora?|intern|estagi[aá]ri[oa]|cto|head of)\b"#,
        options: .caseInsensitive
    )
    private static let places: Set<String> = ["remote", "remoto", "hybrid", "híbrido", "hibrido", "on-site", "onsite", "presencial"]

    init?(_ line: String, inExperience: Bool) {
        guard !line.hasPrefix("•"), !line.hasPrefix("-"), !line.hasPrefix("*") else { return nil }
        let bullet = line.firstIndex(of: "•")
        // Outside an Experience section only a header followed by a bullet is distinctive enough.
        guard bullet != nil || inExperience else { return nil }
        let head = bullet.map { String(line[..<$0]) } ?? line
        let parts = head.components(separatedBy: CharacterSet(charactersIn: "—–"))
            .map { $0.trimmingCharacters(in: .whitespaces) }.filter { !$0.isEmpty }
        guard parts.count >= 2, parts.count <= 5, !CVImport.isDateRange(head.trimmingCharacters(in: .whitespaces)),
              let role = parts.first(where: { Self.isRole($0) }) else { return nil }
        self.role = role
        organization = parts.first { $0 != role && !Self.places.contains($0.lowercased()) } ?? ""
        rest = bullet.map { line[line.index(after: $0)...].trimmingCharacters(in: .whitespaces) } ?? ""
    }

    private static func isRole(_ text: String) -> Bool {
        roleWords.firstMatch(in: text, range: NSRange(text.startIndex..., in: text)) != nil
    }
}
