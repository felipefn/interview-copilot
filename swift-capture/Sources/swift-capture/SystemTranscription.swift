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
        let (buffers, input) = AsyncThrowingStream.makeStream(of: CapturedAudio.self, bufferingPolicy: .bufferingOldest(128))
        let tap = SystemAudioTap { pcm in
            guard pcm.frameLength > 0 else { return }
            guard let copy = CapturedAudio(copying: pcm) else {
                input.finish(throwing: TranscriptionError("Could not copy a captured audio buffer."))
                return
            }
            if case .dropped = input.yield(copy) {
                input.finish(throwing: TranscriptionError("Transcription could not keep up with captured audio."))
            }
        }
        defer {
            tap.stop()
            input.finish()
        }

        let captureFormat: AVAudioFormat
        do {
            captureFormat = try tap.start(source: selected)
        } catch {
            SwiftCapture.stderr("Check System Settings → Privacy & Security → Screen & System Audio Recording for system audio access.\n")
            throw error
        }
        let speechInput = try SpeechAudioSequence(buffers: buffers, from: captureFormat, to: format)
        SwiftCapture.stderr("Transcribing \(selected?.name ?? "system audio") in \(language). Press Ctrl+C to stop.\n")

        try await withThrowingTaskGroup(of: Event.self) { group in
            group.addTask {
                await waitForInterrupt()
                return .interrupted
            }
            if let selected {
                group.addTask {
                    try await tap.maintain(selected, format: captureFormat)
                    return .monitorStopped
                }
            }
            group.addTask {
                if let lastSample = try await analyzer.analyzeSequence(speechInput) {
                    try await analyzer.finalizeAndFinish(through: lastSample)
                } else {
                    await analyzer.cancelAndFinishNow()
                }
                return .finished
            }
            group.addTask {
                var jsonOutput = JSONTranscriptionOutput()
                for try await result in transcriber.results {
                    let text = String(result.text.characters).trimmingCharacters(in: .whitespacesAndNewlines)
                    if json {
                        try jsonOutput.write(text: text, range: result.range, isFinal: result.isFinal)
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
                tap.stop()
                input.finish()
                group.cancelAll()
                await analyzer.cancelAndFinishNow()
                throw error
            }
        }
    }

    private enum Event {
        case interrupted
        case finished
        case monitorStopped
    }
}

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

    mutating func write(text: String, range: CMTimeRange, isFinal: Bool) throws {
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
        FileHandle.standardOutput.write(line)
    }
}

/// Owns the samples handed off by the callback. Its PCM buffer is never mutated after enqueueing.
private struct CapturedAudio: @unchecked Sendable {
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

    init(buffers: AsyncThrowingStream<CapturedAudio, Error>, from source: AVAudioFormat, to target: AVAudioFormat) throws {
        self.buffers = buffers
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
        Iterator(input: buffers.makeAsyncIterator(), converter: converter)
    }

    struct Iterator: AsyncIteratorProtocol {
        var input: AsyncThrowingStream<CapturedAudio, Error>.Iterator
        let converter: AVAudioConverter?

        mutating func next() async throws -> AnalyzerInput? {
            while true {
                let captured = try await input.next()
                guard let converter else { return captured.map { AnalyzerInput(buffer: $0.pcm) } }
                if let converted = try Self.convert(captured, with: converter) {
                    return AnalyzerInput(buffer: converted)
                }
                if captured == nil { return nil }
            }
        }

        private static func convert(_ captured: CapturedAudio?, with converter: AVAudioConverter) throws -> AVAudioPCMBuffer? {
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
