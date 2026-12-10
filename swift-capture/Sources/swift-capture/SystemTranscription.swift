// Adapted from Sources/Cicada/Recognition.swift and Sources/Cicada/AudioFiles.swift
// in Cicada by wquguru and contributors. https://github.com/wquguru/cicada
// Modified for Interview Copilot to transcribe a Core Audio tap in a CLI.
// SPDX-License-Identifier: Apache-2.0
// See LICENSES/Apache-2.0.txt for the license text.

import AVFoundation
import CoreMedia
import Foundation
import Speech

@available(macOS 26, *)
struct SystemTranscription {
    private let transcriber: SpeechTranscriber
    private let analyzer: SpeechAnalyzer
    private let format: AVAudioFormat
    private let language: String

    static func prepare(language: String) async throws -> SystemTranscription {
        guard SpeechTranscriber.isAvailable else {
            throw TranscriptionError("On-device SpeechTranscriber is unavailable on this Mac.")
        }
        guard let locale = await SpeechTranscriber.supportedLocale(equivalentTo: Locale(identifier: language)) else {
            throw TranscriptionError("SpeechTranscriber does not support language '\(language)'.")
        }
        let language = locale.identifier(.bcp47)
        let transcriber = SpeechTranscriber(locale: locale, transcriptionOptions: [],
                                            reportingOptions: [.volatileResults, .fastResults], attributeOptions: [])
        let status = await AssetInventory.status(forModules: [transcriber])
        guard status != .unsupported else {
            throw TranscriptionError("Speech assets for \(language) are unavailable on this Mac.")
        }
        if status != .installed {
            do {
                if let request = try await AssetInventory.assetInstallationRequest(supporting: [transcriber]) {
                    SwiftCapture.stderr("Installing on-device speech assets for \(language)…\n")
                    try await request.downloadAndInstall()
                }
            } catch {
                throw TranscriptionError("Could not install speech assets for \(language): \(error.localizedDescription)")
            }
            guard await AssetInventory.status(forModules: [transcriber]) == .installed else {
                throw TranscriptionError("Speech assets for \(language) are not installed.")
            }
        }
        guard let format = await SpeechAnalyzer.bestAvailableAudioFormat(compatibleWith: [transcriber]) else {
            throw TranscriptionError("No installed speech assets provide an audio format for \(language).")
        }
        let analyzer = SpeechAnalyzer(modules: [transcriber])
        try await analyzer.prepareToAnalyze(in: format)
        return SystemTranscription(transcriber: transcriber, analyzer: analyzer, format: format, language: language)
    }

    func run(json: Bool, sourceID: String = "system", untilInterrupted waitForInterrupt: @escaping @Sendable () async -> Void) async throws {
        let selected = sourceID == "system" ? nil : try AudioSource.discover().resolve(sourceID)
        let trace = TranscriptionTrace.open()
        let capacity = 128
        let (buffers, input) = AsyncThrowingStream.makeStream(of: CapturedAudio.self, bufferingPolicy: .bufferingOldest(capacity))
        let tap = SystemAudioTap(onRender: trace.map { $0.rendered }, onUnitStart: trace.map { $0.newHALEpoch }) { pcm in
            guard pcm.frameLength > 0 else { return }
            guard let copy = CapturedAudio(copying: pcm) else {
                trace?.copiedFailed()
                input.finish(throwing: TranscriptionError("Could not copy a captured audio buffer."))
                return
            }
            let outcome = input.yield(copy)
            trace?.offered(outcome, capacity: capacity)
            if case .dropped = outcome {
                input.finish(throwing: TranscriptionError("Transcription could not keep up with captured audio."))
            }
        }
        defer {
            tap.stop()
            input.finish()
            trace?.sample()
            trace?.write("capture.stopped")
            trace?.flush()
        }

        let captureFormat: AVAudioFormat
        do {
            captureFormat = try tap.start(source: selected)
        } catch {
            SwiftCapture.stderr("Check System Settings → Privacy & Security → Screen & System Audio Recording for system audio access.\n")
            throw error
        }
        let speechInput = try SpeechAudioSequence(buffers: buffers, from: captureFormat, to: format, trace: trace)
        let sampler = trace.map { trace in
            Task {
                while !Task.isCancelled {
                    trace.sample()
                    do { try await Task.sleep(for: .milliseconds(trace.minimal ? 1000 : 250)) }
                    catch { break }
                }
            }
        }
        defer { sampler?.cancel() }
        trace?.write("capture.started", [
            "input_rate": captureFormat.sampleRate, "input_channels": captureFormat.channelCount,
            "speech_rate": format.sampleRate, "speech_channels": format.channelCount,
            "speech_format": format.commonFormat.rawValue, "converting": speechInput.converter != nil,
            "queue_capacity": capacity,
        ])
        SwiftCapture.stderr("Transcribing \(selected?.name ?? "system audio") in \(language). Press Ctrl+C to stop.\n")

        try await withThrowingTaskGroup(of: Event.self) { group in
            group.addTask {
                await waitForInterrupt()
                trace?.write("capture.interrupt")
                return .interrupted
            }
            if let selected {
                group.addTask {
                    try await tap.maintain(selected, format: captureFormat)
                    return .monitorStopped
                }
            }
            group.addTask {
                trace?.write("analyzer.started")
                defer { trace?.write("analyzer.exited", ["cancelled": Task.isCancelled]) }
                if let lastSample = try await analyzer.analyzeSequence(speechInput) {
                    trace?.write("analyzer.input_ended")
                    try await analyzer.finalizeAndFinish(through: lastSample)
                } else {
                    await analyzer.cancelAndFinishNow()
                }
                return .finished
            }
            group.addTask {
                trace?.write("results.started")
                defer { trace?.write("results.exited", ["cancelled": Task.isCancelled]) }
                var jsonOutput = JSONTranscriptionOutput()
                for try await result in transcriber.results {
                    let text = String(result.text.characters).trimmingCharacters(in: .whitespacesAndNewlines)
                    trace?.write("recognizer.result", [
                        "final": result.isFinal, "empty": text.isEmpty,
                        "audio_ms": CMTimeConvertScale(result.range.start, timescale: 1000, method: .roundTowardZero).value,
                    ])
                    if json {
                        try jsonOutput.write(text: text, range: result.range, isFinal: result.isFinal, trace: trace)
                    } else if !text.isEmpty {
                        let label = result.isFinal ? "final" : "partial"
                        FileHandle.standardOutput.write(Data("[\(label)] \(text)\n".utf8))
                    }
                }
                return .finished
            }

            do {
                var remaining = 2
                while remaining > 0, let event = try await group.next() {
                    switch event {
                    case .interrupted:
                        tap.stop()
                        input.finish()
                    case .finished:
                        remaining -= 1
                    case .monitorStopped:
                        break
                    }
                }
                group.cancelAll()
            } catch {
                trace?.write("capture.failed")
                tap.stop()
                input.finish()
                group.cancelAll()
                await analyzer.cancelAndFinishNow()
                throw error
            }
        }
        sampler?.cancel()
        await sampler?.value
    }

    private enum Event {
        case interrupted
        case finished
        case monitorStopped
    }
}

@available(macOS 26, *)
private struct JSONTranscriptionOutput {
    private struct Event: Encodable {
        let type: String
        let segmentID: String
        let text: String
        let timestampMS: Int64

        enum CodingKeys: String, CodingKey {
            case type, text
            case segmentID = "segment_id"
            case timestampMS = "timestamp_ms"
        }
    }

    private let encoder = JSONEncoder()
    private var nextID = 1
    private var partials: [(id: String, range: CMTimeRange)] = []

    mutating func write(text: String, range: CMTimeRange, isFinal: Bool, trace: TranscriptionTrace?) throws {
        let match = partials.firstIndex { $0.range.start == range.start }
            ?? partials.firstIndex { $0.range.start < range.end && range.start < $0.range.end }
        let id: String
        if let match {
            id = partials[match].id
            if isFinal {
                partials.remove(at: match)
            } else {
                partials[match].range = range
            }
        } else {
            id = String(nextID)
            nextID += 1
            if !isFinal { partials.append((id, range)) }
        }

        let timestampMS = CMTimeConvertScale(range.start, timescale: 1000, method: .roundTowardZero).value
        let event = Event(type: isFinal ? "final" : "partial", segmentID: id, text: text, timestampMS: max(0, timestampMS))
        var line = try encoder.encode(event)
        line.append(0x0A)
        // FileHandle writes directly to stdout, so the line is available immediately through a pipe.
        let beforeWrite = trace.map { _ in TranscriptionTrace.now() }
        FileHandle.standardOutput.write(line)
        if let beforeWrite {
            trace?.write("stdout.sent", [
                "segment_id": id, "final": isFinal, "audio_ms": event.timestampMS, "write_start_ns": beforeWrite,
            ])
        }
    }
}

/// Owns the samples handed off by the callback. Its PCM buffer is never mutated after enqueueing.
struct CapturedAudio: @unchecked Sendable {
    let pcm: AVAudioPCMBuffer

    init?(copying source: AVAudioPCMBuffer) {
        guard let copy = AVAudioPCMBuffer(pcmFormat: source.format, frameCapacity: source.frameLength) else { return nil }
        copy.frameLength = source.frameLength
        let sourceBuffers = UnsafeMutableAudioBufferListPointer(source.mutableAudioBufferList)
        let destinationBuffers = UnsafeMutableAudioBufferListPointer(copy.mutableAudioBufferList)
        for (source, destination) in zip(sourceBuffers, destinationBuffers) {
            guard let data = source.mData, let target = destination.mData,
                  source.mDataByteSize <= destination.mDataByteSize else { return nil }
            memcpy(target, data, Int(source.mDataByteSize))
        }
        pcm = copy
    }
}

/// Pulls and converts audio on the analyzer's input task, one buffer at a time.
@available(macOS 26, *)
private struct SpeechAudioSequence: AsyncSequence, Sendable {
    let buffers: AsyncThrowingStream<CapturedAudio, Error>
    let converter: AVAudioConverter?
    let trace: TranscriptionTrace?

    init(buffers: AsyncThrowingStream<CapturedAudio, Error>, from source: AVAudioFormat, to target: AVAudioFormat,
         trace: TranscriptionTrace?) throws {
        self.buffers = buffers
        self.trace = trace
        if source == target {
            converter = nil
        } else {
            guard let converter = AVAudioConverter(from: source, to: target) else {
                throw TranscriptionError("Could not create an audio converter for the speech model.")
            }
            converter.downmix = true
            self.converter = converter
        }
    }

    func makeAsyncIterator() -> Iterator {
        Iterator(input: buffers.makeAsyncIterator(), converter: converter, trace: trace)
    }

    struct Iterator: AsyncIteratorProtocol {
        var input: AsyncThrowingStream<CapturedAudio, Error>.Iterator
        let converter: AVAudioConverter?
        let trace: TranscriptionTrace?

        mutating func next() async throws -> AnalyzerInput? {
            while true {
                let captured = try await input.next()
                if captured != nil { trace?.pulled() }
                guard let converter else {
                    guard let captured else { return nil }
                    trace?.forwarded(captured.pcm)
                    return AnalyzerInput(buffer: captured.pcm)
                }
                if let converted = try Self.convert(captured, with: converter, trace: trace) {
                    trace?.forwarded(converted)
                    return AnalyzerInput(buffer: converted)
                }
                if captured == nil { return nil }
            }
        }

        private static func convert(_ captured: CapturedAudio?, with converter: AVAudioConverter,
                                    trace: TranscriptionTrace?) throws -> AVAudioPCMBuffer? {
            let frames = captured?.pcm.frameLength ?? converter.primeInfo.trailingFrames
            let ratio = converter.outputFormat.sampleRate / converter.inputFormat.sampleRate
            let capacity = AVAudioFrameCount((Double(frames) * ratio).rounded(.up)) + 64
            guard let output = AVAudioPCMBuffer(pcmFormat: converter.outputFormat, frameCapacity: capacity) else {
                throw TranscriptionError("Could not allocate a buffer in the speech model's audio format.")
            }
            // AVAudioConverter calls its input block synchronously to pull this buffer once.
            nonisolated(unsafe) var supplied = false
            var error: NSError?
            let status = converter.convert(to: output, error: &error) { _, inputStatus in
                guard let captured else {
                    inputStatus.pointee = .endOfStream
                    return nil
                }
                if supplied {
                    inputStatus.pointee = .noDataNow
                    return nil
                }
                supplied = true
                inputStatus.pointee = .haveData
                return captured.pcm
            }
            trace?.converted(status, frames: output.frameLength)
            if status == .error {
                throw TranscriptionError("Audio conversion failed: \(error?.localizedDescription ?? "unknown error")")
            }
            return output.frameLength > 0 ? output : nil
        }
    }
}

private struct TranscriptionError: LocalizedError {
    let errorDescription: String?

    init(_ message: String) { errorDescription = message }
}
