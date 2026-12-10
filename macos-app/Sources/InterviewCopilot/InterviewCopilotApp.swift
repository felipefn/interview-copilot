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
        guard model.hasSession else { return .terminateNow }
        Task {
            await model.shutdown()
            sender.reply(toApplicationShouldTerminate: true)
        }
        return .terminateLater
    }
}
