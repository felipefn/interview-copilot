import AppKit
import Foundation
import SwiftUI
@preconcurrency import Translation

@main
struct PrepareLanguages: App {
    @NSApplicationDelegateAdaptor(PreparationDelegate.self) private var delegate
    private let source = Locale.Language(identifier: "en-US")
    private let target = Locale.Language(identifier: "pt-BR")

    private var preparation: TranslationSession.Configuration? {
        guard ProcessInfo.processInfo.environment["IC_TRANSLATION_DOWNLOAD_AUTHORIZED"] == "1" else { return nil }
        return .init(source: source, target: target, preferredStrategy: .lowLatency)
    }

    var body: some Scene {
        Window("Translation Resources Evaluation", id: "translation-resources") {
            Text("English (US) → Portuguese (Brazil)")
                .padding(32)
                .translationTask(preparation) { session in
                    FileHandle.standardOutput.write(Data("prepare requested\n".utf8))
                    do {
                        try await session.prepareTranslation()
                        let availability = LanguageAvailability(preferredStrategy: .lowLatency)
                        let status = await availability.status(from: source, to: target)
                        FileHandle.standardOutput.write(Data("prepare returned: \(status)\n".utf8))
                        exit(status == .installed ? EXIT_SUCCESS : EXIT_FAILURE)
                    } catch {
                        let error = error as NSError
                        FileHandle.standardOutput.write(Data("prepare failed: \(error.domain) \(error.code)\n".utf8))
                        exit(EXIT_FAILURE)
                    }
                }
        }
        .defaultSize(width: 350, height: 100)
    }
}


@MainActor
final class PreparationDelegate: NSObject, NSApplicationDelegate {
    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        NSApp.activate()
        FileHandle.standardOutput.write(Data("preparation app launched\n".utf8))
    }
}
