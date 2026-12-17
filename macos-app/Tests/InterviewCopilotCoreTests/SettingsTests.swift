import Foundation
import Testing
@testable import InterviewCopilotCore

@MainActor
private func withPreferences(_ test: (UserDefaults, SettingsStore) throws -> Void) throws {
    let suite = "interview-copilot.test.\(UUID())"
    let defaults = try #require(UserDefaults(suiteName: suite))
    defer { defaults.removePersistentDomain(forName: suite) }
    try test(defaults, SettingsStore(defaults: defaults))
}

@Test @MainActor func settingsRoundTripKeepsEveryPreferenceExceptDemoMode() throws {
    try withPreferences { defaults, store in
        #expect(try store.load() == PracticeSettings())
        var configuration = SessionConfiguration()
        configuration.profile = .hybrid
        configuration.interviewType = .hiringManager
        configuration.model = .qwen27B
        configuration.api = .openai
        configuration.endpoint = "http://localhost:4321/v1"
        configuration.project = URL(fileURLWithPath: "/tmp/example-project", isDirectory: true)
        configuration.launcher = URL(fileURLWithPath: "/tmp/example-tools/bin/uv")
        configuration.answerStyle = .talkingPoints
        configuration.englishLevel = .b1
        configuration.technicalDepth = .advanced
        configuration.translation.enabled = true
        configuration.translation.translateAnswers = false
        configuration.audioSourceId = "app:org.example.missing-player"
        configuration.autoQuestion = true
        configuration.normalizeTechnicalTerms = false
        configuration.questionSilenceMS = 1_075.5
        configuration.rag = false
        configuration.candidate = URL(fileURLWithPath: "/tmp/example-candidate.toml")
        configuration.jobDescription = URL(fileURLWithPath: "/tmp/example-job.md")
        configuration.demo = true
        try store.save(.init(session: configuration, textSize: 22))

        configuration.demo = false
        let fresh = SettingsStore(defaults: defaults)
        #expect(try fresh.load() == PracticeSettings(session: configuration, textSize: 22))
        let raw = try #require(defaults.data(forKey: SettingsStore.key))
        let record = try #require(JSONSerialization.jsonObject(with: raw) as? [String: Any])
        #expect(record["version"] as? Int == 1)
        #expect(String(decoding: raw, as: UTF8.self).contains(#""provider":"lm-studio""#))
        #expect(!String(decoding: raw, as: UTF8.self).contains("\"demo\""))
    }
}

@Test @MainActor func invalidValuesRetainUsableSettingsAndRejectCredentialsInURLs() throws {
    try withPreferences { defaults, store in
        var settings = PracticeSettings()
        settings.session.endpoint = " http://localhost:4321/api/v1/ "
        settings.session.audioSourceId = "process:123:1700000000:987"
        try store.save(settings)
        #expect(try store.load().session.endpoint == "http://localhost:4321/api/v1")
        settings.session.endpoint = "http://localhost:4321/v1?token=sample-secret"
        settings.session.launcher = URL(string: "https://example.com/launcher?key=sample-secret")
        settings.session.audioSourceId = "process:0:1:0"
        settings.session.questionSilenceMS = .nan
        settings.textSize = 100
        try store.save(settings)
        let loaded = try store.load()
        #expect(loaded.session.endpoint == "http://localhost:4321/api/v1")
        #expect(loaded.session.launcher == nil)
        #expect(loaded.session.audioSourceId == "process:123:1700000000:987")
        #expect(loaded.session.questionSilenceMS == 850)
        #expect(loaded.textSize == 25)
        let raw = try #require(defaults.data(forKey: SettingsStore.key))
        #expect(!String(decoding: raw, as: UTF8.self).contains("sample-secret"))
    }
}

@Test(arguments: [
    "https://localhost:1234/v1", "http://example.org/v1", "http://:secret@localhost/v1",
    "http://localhost:0/v1", "http://localhost:99999/v1", "http://localhost/v1#secret",
    "http://localhost/v1?token=secret", "http://localhost/v1/secret",
])
func rejectsInvalidEndpoint(_ endpoint: String) {
    #expect(SessionConfiguration.localEndpoint(endpoint) == nil)
}

@Test @MainActor func handlesMissingAndCorruptFieldsAndPreservesFutureVersions() throws {
    try withPreferences { defaults, store in
        defaults.set(Data("""
            {"version":1,"settings":{"session":{"profile":"obsolete","rag":false,"questionSilenceMS":-50},"textSize":"bad"}}
            """.utf8), forKey: SettingsStore.key)
        var expected = PracticeSettings()
        expected.session.rag = false
        #expect(try store.load() == expected)
        #expect(try store.load().session.englishLevel == .c1)
        #expect(try store.load().session.interviewType == .mixed)
        #expect(try store.load().session.provider == .lmStudio)
        #expect(try store.load().session.technicalDepth == .adaptive)
        #expect(try store.load().session.translation == TranslationPreferences())

        defaults.set("unreadable", forKey: SettingsStore.key)
        #expect(throws: SettingsStore.StoreError.invalidData) { try store.load() }
        try store.save(expected)
        #expect(try store.load() == expected)

        let future = Data(#"{"version":99,"settings":{"newShape":true}}"#.utf8)
        defaults.set(future, forKey: SettingsStore.key)
        #expect(throws: SettingsStore.StoreError.unsupportedVersion(99)) { try store.load() }
        #expect(throws: SettingsStore.StoreError.unsupportedVersion(99)) { try store.save(expected) }
        #expect(defaults.data(forKey: SettingsStore.key) == future)
        defaults.set("keep", forKey: "unrelated")
        #expect(store.restoreDefaults() == PracticeSettings())
        #expect(defaults.object(forKey: SettingsStore.key) == nil)
        #expect(defaults.string(forKey: "unrelated") == "keep")
    }
}

@Test @MainActor func viewModelLoadsSavesAndRestoresPreferences() throws {
    try withPreferences { defaults, store in
        let first = SessionViewModel(settingsStore: store) { _ in DemoBackendClient() }
        first.configuration.profile = .ai
        first.configuration.audioSourceId = "app:org.example.player"
        first.configuration.demo = true
        first.configuration.endpoint = "http://localhost:1235"
        first.textSize = 21

        let reopened = SessionViewModel(settingsStore: store) { _ in DemoBackendClient() }
        #expect(reopened.configuration.profile == .ai)
        #expect(reopened.configuration.audioSourceId == "app:org.example.player")
        #expect(reopened.configuration.endpoint == "http://localhost:1235/v1")
        #expect(!reopened.configuration.demo)
        #expect(reopened.textSize == 21)
        reopened.restoreDefaults()
        #expect(reopened.configuration == SessionConfiguration())
        #expect(reopened.textSize == PracticeSettings.defaultTextSize)
        #expect(defaults.object(forKey: SettingsStore.key) == nil)
    }
}
