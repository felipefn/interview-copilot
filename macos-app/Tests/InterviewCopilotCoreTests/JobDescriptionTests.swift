import Foundation
import Testing
@testable import InterviewCopilotCore

@Test func importsEditsAndRemovesTheLocalJobWithoutChangingTheSelectedTextFile() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: "ic-job-\(UUID())")
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
    defer { try? FileManager.default.removeItem(at: directory) }
    let source = directory.appending(path: "fictional.md")
    let original = Data([0xef, 0xbb, 0xbf]) + Data("Fictitious vacancy\r\nQueue design\n".utf8)
    try original.write(to: source)
    let imported = try await JobDescriptionStore.readSelectedFile(source)
    #expect(imported.description == "Fictitious vacancy\r\nQueue design\n")

    let store = JobDescriptionStore(directory: directory.appending(path: "private"))
    #expect(try await store.load() == nil)
    try await store.save(imported, replacing: nil)
    let updated = JobDescription(title: "Fixture Engineer", company: "Fictional Workshop",
                                 description: imported.description + "Revised listing")
    try await store.save(updated, replacing: imported)
    #expect(try await store.load() == updated)
    #expect(try await JobDescriptionStore.readSelectedFile(store.file) == updated)
    #expect(try Data(contentsOf: source) == original)
    for (url, mode) in [(store.file, 0o600), (store.file.deletingLastPathComponent(), 0o700)] {
        #expect(try FileManager.default.attributesOfItem(atPath: url.path)[.posixPermissions] as? Int == mode)
    }
    await #expect(throws: JobDescriptionStore.Failure.changed) { try await store.remove(replacing: imported) }
    try await store.remove(replacing: updated)
    #expect(try await store.load() == nil)
    #expect(!FileManager.default.fileExists(atPath: store.file.path))
    #expect(FileManager.default.fileExists(atPath: source.path))
}

@Test func rejectsInvalidJobTextAndBlankEditorRecords() async throws {
    let directory = FileManager.default.temporaryDirectory.appending(path: "ic-job-\(UUID())")
    try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
    defer { try? FileManager.default.removeItem(at: directory) }
    let file = directory.appending(path: "invalid.txt")
    try Data([0xff, 0xfe, 0xfe]).write(to: file)
    await #expect(throws: JobDescriptionStore.Failure.invalid) { try await JobDescriptionStore.readSelectedFile(file) }
    let store = JobDescriptionStore(directory: directory.appending(path: "private"))
    await #expect(throws: JobDescriptionStore.Failure.invalid) {
        try await store.save(JobDescription(title: "Fictional title", description: " "), replacing: nil)
    }
    #expect(!FileManager.default.fileExists(atPath: store.file.path))
}
