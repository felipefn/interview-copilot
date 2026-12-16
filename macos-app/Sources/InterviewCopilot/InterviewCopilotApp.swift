import AppKit
import InterviewCopilotCore
import SwiftUI

@main
struct InterviewCopilotApp: App {
    @NSApplicationDelegateAdaptor(PracticeAppDelegate.self) private var delegate

    var body: some Scene {
        Window("Interview Copilot", id: "practice") {
            PracticeView(model: delegate.model)
                .frame(minWidth: 735, minHeight: 535)
        }
        .defaultSize(width: 1080, height: 735)
    }
}

@MainActor
final class PracticeAppDelegate: NSObject, NSApplicationDelegate {
    private var terminationPending = false
    let model = SessionViewModel(settingsStore: SettingsStore(), historyStore: SessionHistoryStore()) { configuration in
        if configuration.demo { return DemoBackendClient() }
        return BackendProcessClient()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        if ProcessInfo.processInfo.arguments.contains("--demo") {
            model.configuration.demo = true
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }

    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        if terminationPending { return .terminateCancel }
        model.releaseTranslations()
        guard model.hasSession else { return .terminateNow }
        terminationPending = true
        model.stop()
        Task {
            await model.shutdown()
            terminationPending = false
            sender.terminate(nil)
        }
        // Keep the main run loop available to the session and history tasks during shutdown.
        return .terminateCancel
    }
}
