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

            func finishBlock() {
                guard !block.isEmpty else { return }
                let excerpt = block.joined(separator: "\n")
                var record = ProfileRecord(kind: kind, source: document.source)
                record.excerpt = excerpt
                record.page = document.source == .pdf ? pageIndex + 1 : nil
                let lines = block.map { $0.trimmingCharacters(in: .whitespaces) }
                var narrative: [String] = []
                for line in lines {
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
                if let heading = section(line) {
                    finishBlock()
                    kind = heading
                } else if line.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty {
                    finishBlock()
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
