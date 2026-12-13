import AppKit
import CoreText
import Foundation
import InterviewCopilotCore
import SwiftUI

@MainActor
struct ProfileProbe: NSViewRepresentable {
    let id: String
    static let views = NSMapTable<NSString, NSView>.strongToWeakObjects()

    func makeNSView(context: Context) -> NSView { ProbeView() }
    func updateNSView(_ view: NSView, context: Context) { Self.views.setObject(view, forKey: id as NSString) }

    private final class ProbeView: NSView {
        override func hitTest(_ point: NSPoint) -> NSView? { nil }
    }
}

@MainActor
enum ProfileHarness {
    private enum Failure: Error { case check(String), timeout(String) }

    private static let directory = URL(fileURLWithPath: ProcessInfo.processInfo.environment["IC_CV_DIRECTORY"] ?? "/nonexistent")
    static let store = ProfessionalProfileStore(directory: directory.appending(path: "profile"))
    static let pdf = directory.appending(path: "fictional-resume.pdf")
    static var editorLoaded = false
    static var importClicked = false
    static var importedCount = 0
    static var requestDeletion: (() -> Void)?
    static var confirmDeletion: (() -> Void)?

    static func run(_ model: SessionViewModel) async {
        guard let project = ProcessInfo.processInfo.environment["IC_CV_PROJECT"] else { return }
        do {
            try makePDF()
            try await wait("main window", 10) { NSApp.windows.contains { $0.isVisible && $0.title == "Interview Copilot" } }
            NSApp.activate()
            try await click("open")
            try await wait("editor loaded", 6) { editorLoaded }
            try await click("import-professional-cv")
            try await wait("import button action", 5) { importClicked }
            try await wait("rows on three pages", 10) {
                ["Fictional Queue Engineer", "Pending outbox duty", "Discard outbox entry"].allSatisfy { anchor($0) != nil }
            }
            record("pdf-imported", ["pages": 3, "pending_records": 3])
            try await click("edit-professional-record")
            try await wait("title field mounted", 5) { anchor("professional-record-title") != nil }
            try await wait("record title field", 5) { titleField != nil }
            guard let field = titleField, let window = field.window else { throw Failure.check("title field") }
            window.makeFirstResponder(field)
            guard let editor = field.currentEditor() as? NSTextView else { throw Failure.check("title editing") }
            editor.selectAll(nil)
            editor.insertText("Corrected Durable Outbox Engineer", replacementRange: editor.selectedRange())
            window.makeFirstResponder(nil)
            try await click("apply-professional-record")
            try await wait("edited row", 6) { anchor("Corrected Durable Outbox Engineer") != nil }
            try await click("confirm-professional-record")
            requestDeletion?()
            try await wait("delete confirmation visible", 5) { anchor("confirm-delete-professional-record") != nil }
            confirmDeletion?()
            try await wait("deleted row", 8) { anchor("Discard outbox entry") == nil }
            try await click("save-professional-profile")
            try await wait("active managed profile", 8) { model.configuration.candidate == store.file }
            guard let profile = try await store.load() else { throw Failure.check("saved profile") }
            let confirmed = profile.records.filter { $0.status == .confirmed }
            try check(profile.records.count == 2 && confirmed.count == 1, "saved review state")
            guard let selected = confirmed.first else { throw Failure.check("confirmed record") }
            try check(selected.title == "Corrected Durable Outbox Engineer" && selected.page == 1 &&
                      selected.excerpt.contains("Fictional Queue Engineer"), "edited title and intact excerpt")
            record("profile-saved", ["confirmed": 1, "pending": 1, "deleted": 1, "source_page": 1])

            model.configuration.project = URL(fileURLWithPath: project, isDirectory: true)
            model.configuration.profile = .ai
            model.configuration.model = .qwen9B
            model.configuration.inspectAnswers = true
            model.setHistoryEnabled(true)
            model.start()
            try await wait("capture ready", 35) {
                model.state == .error || (model.state == .listening && model.diagnostic?.contains("Transcribing") == true)
            }
            try check(model.state == .listening, "capture")
            try await playQuestion()
            try await wait("question transcript", 20) { model.canRequest && model.transcript.contains { $0.final } }
            model.requestAnswer()
            try await wait("completed local answer and inspector", 55) {
                model.state == .listening && model.answerInspection?.status == "completed"
            }
            guard let section = model.answerInspection?.sections.first(where: { $0.id == "Professional grounding" }),
                  let data = section.text.data(using: .utf8),
                  let details = try JSONSerialization.jsonObject(with: data) as? [String: Any],
                  let records = details["included"] as? [[String: Any]] else { throw Failure.check("inspector") }
            try check(records.count == 1 && records.first?["id"] as? String == selected.id &&
                      records.first?["source"] as? String == "cv_pdf" &&
                      records.first?["page"] as? Int == 1, "only reviewed record used")
            try check(!section.text.contains("PENDING_OUTBOX_SENTINEL"), "pending content excluded")
            await model.shutdown()
            try check(!FileManager.default.fileExists(atPath: directory.appending(path: "history").path),
                      "CV answers kept out of SQLite")
            record("passed", ["records_included": 1, "inspector_source": "cv_pdf", "sqlite_created": false])
            exit(EXIT_SUCCESS)
        } catch {
            record("failed", ["check": String(describing: error), "state": model.state.rawValue,
                              "diagnostic_code": model.failureDiagnostic ?? "", "suggestions": importedCount])
            await model.shutdown()
        }
        exit(EXIT_FAILURE)
    }

    private static func makePDF() throws {
        var box = CGRect(x: 0, y: 0, width: 612, height: 792)
        guard let document = CGContext(pdf as CFURL, mediaBox: &box, nil) else { throw Failure.check("PDF fixture") }
        let font = CTFontCreateWithName("Helvetica" as CFString, 13, nil)
        for page in [
            ["Professional Experience", "Fictional Queue Engineer", "Company: Fictional Workshop",
             "I exercised a durable outbox in an isolated test environment.", "Results: Replayed 12 mocked outbox tasks."],
            ["Professional Experience", "Pending outbox duty", "PENDING_OUTBOX_SENTINEL"],
            ["Professional Experience", "Discard outbox entry", "Fictional discard fixture"],
        ] {
            document.beginPDFPage(nil)
            for (index, line) in page.enumerated() {
                document.textPosition = CGPoint(x: 55, y: 730 - 20 * index)
                let text = NSAttributedString(string: line, attributes: [.init(kCTFontAttributeName as String): font])
                CTLineDraw(CTLineCreateWithAttributedString(text), document)
            }
            document.endPDFPage()
        }
        document.closePDF()
    }

    private static var titleField: NSTextField? {
        everyView.compactMap { $0 as? NSTextField }.first { $0.stringValue == "Fictional Queue Engineer" && $0.isEditable }
    }

    private static var everyView: [NSView] {
        func all(_ view: NSView) -> [NSView] { [view] + view.subviews.flatMap { all($0) } }
        return NSApp.windows.filter(\.isVisible).compactMap(\.contentView).flatMap { all($0) }
    }

    private static func anchor(_ id: String) -> NSView? {
        guard let view = ProfileProbe.views.object(forKey: id as NSString), view.window?.isVisible == true else { return nil }
        return view
    }

    private static func click(_ id: String) async throws {
        try await wait("rendered control \(id)", 10) { anchor(id) != nil }
        guard let view = anchor(id), let window = view.window else { throw Failure.check("control") }
        let point = view.convert(NSPoint(x: view.bounds.midX, y: view.bounds.midY), to: nil)
        for type in [NSEvent.EventType.leftMouseDown, .leftMouseUp] {
            guard let event = NSEvent.mouseEvent(with: type, location: point, modifierFlags: [],
                                                timestamp: ProcessInfo.processInfo.systemUptime,
                                                windowNumber: window.windowNumber, context: nil,
                                                eventNumber: 1, clickCount: 1, pressure: type == .leftMouseDown ? 1 : 0) else {
                throw Failure.check("mouse event")
            }
            NSApp.postEvent(event, atStart: false)
        }
        try await Task.sleep(for: .milliseconds(200))
    }

    private static func playQuestion() async throws {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/usr/bin/afplay")
        process.arguments = [directory.appending(path: "question.aiff").path]
        let (exit, notify) = AsyncStream<Int32>.makeStream()
        process.terminationHandler = { process in
            notify.yield(process.terminationStatus)
            notify.finish()
        }
        try process.run()
        for await status in exit where status != 0 { throw Failure.check("synthetic audio") }
    }

    private static func wait(_ label: String, _ seconds: Double, _ condition: () -> Bool) async throws {
        let deadline = ContinuousClock.now + .seconds(seconds)
        while !condition() {
            if ContinuousClock.now >= deadline { throw Failure.timeout(label) }
            try await Task.sleep(for: .milliseconds(20))
        }
    }

    private static func check(_ condition: Bool, _ label: String) throws {
        if !condition { throw Failure.check(label) }
    }

    private static func record(_ event: String, _ fields: [String: Any] = [:]) {
        let object = fields.merging(["event": event, "monotonic_s": ProcessInfo.processInfo.systemUptime]) { last, _ in last }
        guard var line = try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys]) else { return }
        line.append(10)
        FileHandle.standardOutput.write(line)
    }
}
