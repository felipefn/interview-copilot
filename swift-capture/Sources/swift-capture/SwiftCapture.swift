import AVFoundation
import Dispatch
import Foundation
import ScreenCaptureKit

@main
struct SwiftCapture {
    static let usage = """
        swift-capture — monitor output audio on macOS

        Usage:
          swift-capture <command> [options]

        Commands:
          list-apps               List applications visible to ScreenCaptureKit, with
                                  their bundle identifier, pid, and name.
                                  (requires Screen Recording permission)

          capture <bundleID>      Capture the output audio of a running application and
                                  print one line per second with the number of audio
                                  buffers received and the RMS level. Stops on Ctrl+C.
                                  Nothing is written to disk.
                                  (requires Screen Recording permission)

          list-audio-sources [--json]
                                  List audio sources registered with Core Audio.

          check-audio-source <id>
                                  Check discoverability without recording or requesting capture permission.

          capture-system [--audio-source <id>]
                                  Monitor stereo output with Core Audio Process Taps.
                                  Prints buffers, samples, RMS, peak, and format each second.
                                  (requires macOS 14.2+ and System Audio Recording permission)

          transcribe-system --language <locale> [--json] [--audio-source <id>]
                                  Print partial and final on-device transcriptions.
                                  Audio source defaults to system, or use an ID from list-audio-sources.
                                  Use --json for JSON Lines on stdout.
                                  (requires macOS 26+ and System Audio Recording permission)
        """

    static func main() async {
        let args = Array(CommandLine.arguments.dropFirst())
        guard let command = args.first else {
            print(usage)
            exit(64)
        }

        switch command {
        case "list-apps":
            await listApps()
        case "list-audio-sources":
            listAudioSources(Array(args.dropFirst()))
        case "check-audio-source":
            checkAudioSource(Array(args.dropFirst()))
        case "capture":
            await capture(Array(args.dropFirst()))
        case "capture-system":
            await captureSystem(Array(args.dropFirst()))
        case "transcribe-system":
            await transcribeSystem(Array(args.dropFirst()))
        default:
            stderr("Unknown command: \(command)\n")
            print(usage)
            exit(64)
        }
    }

    // MARK: - Commands

    static func listApps() async {
        do {
            let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
            for app in content.applications {
                print("\(app.bundleIdentifier)\t\(app.processID)\t\(app.applicationName)")
            }
        } catch {
            reportContentError(error)
            exit(2)
        }
    }

    static func capture(_ args: [String]) async {
        guard let bundleID = args.first, !bundleID.isEmpty else {
            stderr("Usage: swift-capture capture <bundleID>\n")
            stderr("Tip: run 'swift-capture list-apps' to see the available bundle identifiers.\n")
            exit(64)
        }

        // 1. Discover running applications and displays (requires Screen Recording permission).
        let content: SCShareableContent
        do {
            content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        } catch {
            reportContentError(error)
            exit(2)
        }

        // 2. Resolve the target application.
        guard let app = content.applications.first(where: { $0.bundleIdentifier == bundleID }) else {
            stderr("Application '\(bundleID)' is not currently running.\n")
            stderr("Available bundle identifiers:\n")
            for candidate in content.applications {
                stderr("  \(candidate.bundleIdentifier)\t\(candidate.applicationName)\n")
            }
            exit(3)
        }

        guard let display = content.displays.first else {
            stderr("No display is available to capture from.\n")
            exit(1)
        }

        // 3. Configure the stream: application output audio only.
        //    The microphone is NOT captured (`captureMicrophone` stays at its default, false).
        let filter = SCContentFilter(
            display: display,
            including: [app],
            exceptingWindows: []
        )

        let configuration = SCStreamConfiguration()
        configuration.capturesAudio = true
        configuration.sampleRate = 48_000
        configuration.channelCount = 2
        configuration.excludesCurrentProcessAudio = true
        // SCK always requires a video size; we only consume audio, but a 1x1
        // size makes `startCapture` fail (CG error 1003, "The stream is nil."),
        // so we use a small 640x360 frame instead.
        configuration.width = 640
        configuration.height = 360

        let monitor = AudioMonitor()
        let stream = SCStream(filter: filter, configuration: configuration, delegate: monitor)

        do {
            try stream.addStreamOutput(
                monitor,
                type: .audio,
                sampleHandlerQueue: DispatchQueue(label: "swift-capture.audio", qos: .userInitiated)
            )
        } catch {
            stderr("Failed to register the audio output: \(error.localizedDescription)\n")
            exit(1)
        }

        do {
            try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
                stream.startCapture { error in
                    if let error {
                        continuation.resume(throwing: error)
                    } else {
                        continuation.resume()
                    }
                }
            }
        } catch {
            stderr("Failed to start capture: \(error.localizedDescription)\n")
            reportStartError(error)
            exit(1)
        }

        print("Capturing output audio from '\(app.applicationName)' (bundle \(bundleID), pid \(app.processID))")
        print("One line per second below; press Ctrl+C to stop.")

        let startTime = Date()

        // 4. Run until the user presses Ctrl+C or the stream stops on its own
        //    (e.g. the target app quits), then release resources.
        await withInterruptHandler { interrupt in
            await withTaskGroup(of: Void.self) { group in
                group.addTask { await waitForSignal(interrupt) }
                group.addTask { await monitor.waitUntilStopped() }
                group.addTask { await reportAudio(monitor, since: startTime) }
                _ = await group.next()
                group.cancelAll()
            }

            if !monitor.hasStopped {
                await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
                    stream.stopCapture { _ in continuation.resume() }
                }
            }
            printCaptureSummary(monitor, since: startTime)
        }
    }

    static func captureSystem(_ args: [String]) async {
        var options = args
        guard let sourceID = takeSource(&options), options.isEmpty else {
            stderr("Usage: swift-capture capture-system [--audio-source <id>]\n")
            exit(64)
        }
        guard #available(macOS 14.2, *) else {
            stderr("capture-system requires macOS 14.2 or later.\n")
            exit(1)
        }

        let monitor = AudioMonitor()
        let tap = SystemAudioTap(onAudio: monitor.recordSystemAudio)
        do {
            let selected = sourceID == "system" ? nil : try AudioSource.discover().resolve(sourceID)
            try await withInterruptHandler { interrupt in
                let format = try tap.start(source: selected)
                defer { tap.stop() }
                monitor.setFormat("\(Int(format.sampleRate)) Hz, \(format.channelCount) ch, float32 planar")
                let startTime = Date()

                print("Capturing \(selected?.name ?? "stereo system audio") with Core Audio Process Taps.")
                print("One line per second below; press Ctrl+C to stop.")
                try await withThrowingTaskGroup(of: Void.self) { group in
                    group.addTask { await waitForSignal(interrupt) }
                    group.addTask { await reportAudio(monitor, since: startTime) }
                    if let selected {
                        group.addTask { try await tap.maintain(selected, format: format) }
                    }
                    _ = try await group.next()
                    group.cancelAll()
                }
                printCaptureSummary(monitor, since: startTime)
            }
        } catch let error as AudioSourceError {
            stderr("\(error.localizedDescription)\n")
            exit(error.exitCode)
        } catch {
            stderr("Failed to start system audio capture: \(error.localizedDescription)\n")
            stderr("Check System Settings → Privacy & Security → Screen & System Audio Recording for system audio access.\n")
            exit(1)
        }
    }

    static func transcribeSystem(_ args: [String]) async {
        var options = args
        let jsonOption = options.firstIndex(of: "--json")
        if let jsonOption { options.remove(at: jsonOption) }
        guard let sourceID = takeSource(&options), options.count == 2,
              options[0] == "--language", !options[1].hasPrefix("--"),
              !options[1].trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else {
            stderr("Usage: swift-capture transcribe-system --language <locale> [--json] [--audio-source <id>]\n")
            exit(64)
        }
        guard #available(macOS 26, *) else {
            stderr("transcribe-system requires macOS 26 or later.\n")
            exit(1)
        }

        do {
            let session = try await SystemTranscription.prepare(language: options[1])
            try await withInterruptHandler { interrupt in
                try await session.run(json: jsonOption != nil, sourceID: sourceID) { await waitForSignal(interrupt) }
            }
        } catch let error as AudioSourceError {
            stderr("\(error.localizedDescription)\n")
            exit(error.exitCode)
        } catch {
            stderr("System audio transcription failed: \(error.localizedDescription)\n")
            exit(1)
        }
    }

    // MARK: - Helpers

    static func listAudioSources(_ options: [String]) {
        guard options.isEmpty || options == ["--json"] else {
            stderr("Usage: swift-capture list-audio-sources [--json]\n")
            exit(64)
        }
        guard #available(macOS 14.2, *) else {
            stderr("list-audio-sources requires macOS 14.2 or later.\n")
            exit(1)
        }
        do {
            let sources = try AudioSource.discover().sources
            if options == ["--json"] {
                let encoder = JSONEncoder()
                encoder.keyEncodingStrategy = .convertToSnakeCase
                var line = try encoder.encode(sources)
                line.append(10)
                FileHandle.standardOutput.write(line)
            } else {
                print("system\tSystem Audio")
                for source in sources {
                    let layout = source.processes.map { "\($0.pid):\($0.audioObjectId)" }.joined(separator: ", ")
                    print("\(source.id)\t\(source.name)\t\(source.bundleId ?? "—")\t\(layout)")
                }
            }
        } catch let error as AudioSourceError {
            stderr("\(error.localizedDescription)\n")
            exit(error.exitCode)
        } catch {
            stderr("Could not encode the audio source list.\n")
            exit(1)
        }
    }

    static func checkAudioSource(_ options: [String]) {
        guard options.count == 1, let id = options.first, !id.isEmpty else { exit(64) }
        guard #available(macOS 26, *) else { exit(69) }
        do {
            try AudioSource.checkAvailability(id)
        } catch let error as AudioSourceError {
            exit(error.exitCode)
        } catch {
            exit(78)
        }
    }

    private static func takeSource(_ options: inout [String]) -> String? {
        guard let index = options.firstIndex(of: "--audio-source") else { return "system" }
        guard index + 1 < options.count else { return nil }
        let value = options[index + 1]
        guard !value.isEmpty, !value.hasPrefix("--") else { return nil }
        options.removeSubrange(index...(index + 1))
        return value
    }

    private static func reportAudio(_ monitor: AudioMonitor, since startTime: Date) async {
        while !Task.isCancelled {
            try? await Task.sleep(nanoseconds: 1_000_000_000)
            if Task.isCancelled { break }
            let stats = monitor.snapshotAndReset()
            let elapsed = Int(Date().timeIntervalSince(startTime))
            let rms = stats.sampleCount > 0 ? sqrt(stats.sumSquares / Double(stats.sampleCount)) : 0
            let db = rms > 0 ? 20 * log10(rms) : -120
            let rmsText: String
            if stats.sampleCount == 0 {
                rmsText = "n/a"
            } else {
                rmsText = rms > 0 ? String(format: "%.4f (%.1f dBFS)", rms, db) : "0.0000 (silent)"
            }
            print(String(
                format: "[t+%03ds] buffers=%d  samples=%lld  rms=%@  peak=%.4f  format=%@",
                Int32(elapsed),
                Int32(stats.buffers),
                Int64(stats.sampleCount),
                rmsText,
                stats.peak,
                stats.format
            ))
        }
    }

    private static func printCaptureSummary(_ monitor: AudioMonitor, since startTime: Date) {
        let totals = monitor.totals()
        let duration = Date().timeIntervalSince(startTime)
        print(String(
            format: "Stopped after %.1fs — %d audio buffers in total (%lld samples). Nothing was written to disk.",
            duration,
            Int32(totals.buffers),
            Int64(totals.sampleCount)
        ))
    }

    private static func withInterruptHandler(_ body: (OnceResumer) async throws -> Void) async rethrows {
        let previousHandler = signal(SIGINT, SIG_IGN)
        let source = DispatchSource.makeSignalSource(signal: SIGINT, queue: DispatchQueue.global())
        let interrupt = OnceResumer()
        source.setEventHandler {
            guard interrupt.fire() else { return }
            stderr("\nReceived Ctrl+C — stopping capture...\n")
        }
        source.activate()
        defer {
            source.cancel()
            signal(SIGINT, previousHandler)
        }
        try await body(interrupt)
    }

    private static func waitForSignal(_ interrupt: OnceResumer) async {
        await withTaskCancellationHandler {
            await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
                interrupt.install { continuation.resume() }
            }
        } onCancel: {
            interrupt.fire()
        }
    }

    /// Prints a user-friendly diagnostic for a failed `SCShareableContent` fetch.
    private static func reportContentError(_ error: Error) {
        stderr("Could not enumerate capture targets: \(error.localizedDescription)\n")
        if looksLikePermissionError(error) {
            stderr(permissionHint)
        }
    }

    /// Prints a user-friendly diagnostic for a failed `startCapture`.
    private static func reportStartError(_ error: Error) {
        if looksLikePermissionError(error) {
            stderr(permissionHint)
            return
        }
        switch Int32((error as NSError).code) {
        case -3818:
            stderr("Audio capture failed to start. Make sure the app is actually producing sound (not muted).\n")
        case -3815, -3813, -3814:
            stderr("No valid capture source for the requested application/display/windows.\n")
        case -3812:
            stderr("Invalid stream parameters.\n")
        default:
            break
        }
    }

    private static func looksLikePermissionError(_ error: Error) -> Bool {
        let message = error.localizedDescription.lowercased()
        return message.contains("tcc")
            || message.contains("permission")
            || message.contains("denied")
            || message.contains("recus")
            || message.contains("screen recording")
            || message.contains("captura de tela")
    }

    private static let permissionHint = """
        Hint: Screen Recording permission appears to be denied for your terminal.
          1. System Settings → Privacy & Security → Screen Recording
          2. Enable the checkbox for your terminal app (Terminal, iTerm, ...)
          3. Quit and restart the terminal, then run the command again
        """

    static func stderr(_ message: String) {
        FileHandle.standardError.write(Data(message.utf8))
    }
}
