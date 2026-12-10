import Accelerate
import AVFoundation
import Darwin
import Foundation
import Synchronization

/// Expected sample time advances by the frame count supplied by HAL.
struct CaptureContinuity {
    private var expected: Double?

    mutating func advance(sampleTime: Double, frames: UInt32) -> Double {
        guard sampleTime.isFinite else { expected = nil; return 0 }
        let delta = expected.map { sampleTime - $0 } ?? 0
        expected = sampleTime + Double(frames)
        // Avoid counting sub-frame rounding in the device sample clock.
        return abs(delta) >= 1 ? delta : 0
    }
}

@available(macOS 26, *)
final class TranscriptionTrace: @unchecked Sendable {
    private final class AudioCounters {
        let full: Bool
        let buffers = Atomic<UInt64>(0)
        let frames = Atomic<UInt64>(0)
        let signalBuffers = Atomic<UInt64>(0)
        let peak = Atomic<UInt32>(0)
        let energy = Atomic<UInt64>(0)
        let measured = Atomic<UInt64>(0)

        init(full: Bool) { self.full = full }

        func record(_ pcm: AVAudioPCMBuffer) {
            buffers.wrappingAdd(1, ordering: .relaxed)
            frames.wrappingAdd(UInt64(pcm.frameLength), ordering: .relaxed)
            let (level, squareSum) = amplitude(pcm)
            let count = UInt64(pcm.frameLength) * UInt64(pcm.format.channelCount)
            if squareSum.isFinite, squareSum >= 0, squareSum * 16_777_216 < Double(UInt64.max) {
                energy.wrappingAdd(UInt64((squareSum * 16_777_216).rounded()), ordering: .relaxed)
                measured.wrappingAdd(count, ordering: .relaxed)
            }
            if level > 0.0001 {
                signalBuffers.wrappingAdd(1, ordering: .relaxed)
            }
            if full { TranscriptionTrace.maximum(peak, level.bitPattern) }
        }

        func snapshot() -> [String: Any] {
            [
                "buffers": buffers.load(ordering: .relaxed), "frames": frames.load(ordering: .relaxed),
                "signal_buffers": signalBuffers.load(ordering: .relaxed),
                "peak": Float(bitPattern: peak.exchange(0, ordering: .relaxed)),
                "energy_q24": energy.load(ordering: .relaxed), "samples_measured": measured.load(ordering: .relaxed),
            ]
        }

        private func amplitude(_ pcm: AVAudioPCMBuffer) -> (Float, Double) {
            var peak: Float = 0
            var squareSum: Double = 0
            let frames = Int(pcm.frameLength)
            let channels = Int(pcm.format.channelCount)
            let stride = pcm.stride
            guard frames > 0 else { return (0, 0) }
            for channel in 0..<channels {
                if let data = pcm.floatChannelData {
                    var squares: Float = 0
                    vDSP_svesq(data[channel], stride, &squares, vDSP_Length(frames))
                    squareSum += Double(squares)
                    if full {
                        var value: Float = 0
                        vDSP_maxmgv(data[channel], stride, &value, vDSP_Length(frames))
                        if value.isFinite { peak = max(peak, value) }
                    }
                } else if let data = pcm.int16ChannelData {
                    var sum: Int64 = 0
                    for frame in 0..<frames {
                        let sample = Int64(data[channel][frame * stride])
                        sum += sample * sample
                        if full { peak = max(peak, abs(Float(sample)) / 32768) }
                    }
                    squareSum += Double(sum) / (32768 * 32768)
                } else if let data = pcm.int32ChannelData {
                    for frame in 0..<frames {
                        let sample = Double(data[channel][frame * stride]) / 2147483648
                        squareSum += sample * sample
                        if full { peak = max(peak, abs(Float(sample))) }
                    }
                }
            }
            let rms = Float(sqrt(squareSum / Double(frames * channels)))
            return (full ? peak : rms, squareSum)
        }
    }

    private let output: FileHandle
    let minimal: Bool
    private let limit = 8192
    private var pending: [[String: Any]] = []
    private var omitted = 0
    private let writeLock = NSLock()
    private let hal: AudioCounters
    private let speech: AudioCounters
    // Only the HAL callback touches this value. The audio unit stops before its callback is replaced.
    private var continuity = CaptureContinuity()
    private let renderErrors = Atomic<UInt64>(0)
    private let lastRenderError = Atomic<Int32>(0)
    private let halEpoch = Atomic<UInt64>(0)
    private let lastRenderNS = Atomic<UInt64>(0)
    private let maxRenderIntervalUS = Atomic<UInt32>(0)
    private let validSampleTimestamps = Atomic<UInt64>(0)
    private let gapFrames = Atomic<UInt64>(0)
    private let overlapFrames = Atomic<UInt64>(0)
    private let copyFailures = Atomic<UInt64>(0)
    private let enqueued = Atomic<UInt64>(0)
    private let dequeued = Atomic<UInt64>(0)
    private let dropped = Atomic<UInt64>(0)
    private let afterFinish = Atomic<UInt64>(0)
    private let maxQueue = Atomic<UInt32>(0)
    private let conversions = Atomic<UInt64>(0)
    private let emptyConversions = Atomic<UInt64>(0)
    private let conversionErrors = Atomic<UInt64>(0)

    static func open() -> TranscriptionTrace? {
        guard let directory = ProcessInfo.processInfo.environment["IC_TRANSCRIPTION_TRACE_DIR"], !directory.isEmpty else { return nil }
        let file = URL(fileURLWithPath: directory, isDirectory: true).appending(path: "capture-\(getpid()).jsonl")
        let descriptor = Darwin.open(file.path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0o600)
        guard descriptor >= 0 else { return nil }
        let minimal = ProcessInfo.processInfo.environment["IC_TRANSCRIPTION_TRACE_MODE"] == "minimal"
        return TranscriptionTrace(output: FileHandle(fileDescriptor: descriptor, closeOnDealloc: true), minimal: minimal)
    }

    init(output: FileHandle, minimal: Bool) {
        self.output = output
        self.minimal = minimal
        self.hal = AudioCounters(full: !minimal)
        self.speech = AudioCounters(full: !minimal)
    }

    static func now() -> UInt64 { clock_gettime_nsec_np(CLOCK_UPTIME_RAW) }

    private static func maximum(_ value: borrowing Atomic<UInt32>, _ candidate: UInt32) {
        var current = value.load(ordering: .relaxed)
        while candidate > current {
            let update = value.compareExchange(expected: current, desired: candidate, ordering: .relaxed)
            if update.exchanged { return }
            current = update.original
        }
    }

    /// Called off the audio thread, before each start or re-open of a stopped AudioUnit.
    func newHALEpoch() {
        continuity = CaptureContinuity()
        lastRenderNS.store(0, ordering: .relaxed)
        halEpoch.wrappingAdd(1, ordering: .relaxed)
    }

    /// Realtime path. Work is limited to clock reads, peak measurement and lock-free counters.
    func rendered(_ pcm: AVAudioPCMBuffer?, stamp: AudioTimeStamp, frames: UInt32, status: OSStatus) {
        let now = Self.now()
        let last = lastRenderNS.exchange(now, ordering: .relaxed)
        if last > 0, now >= last {
            Self.maximum(maxRenderIntervalUS, UInt32(clamping: (now - last) / 1000))
        }
        let sampleTime = stamp.mFlags.contains(.sampleTimeValid) ? stamp.mSampleTime : .nan
        if sampleTime.isFinite {
            validSampleTimestamps.wrappingAdd(1, ordering: .relaxed)
        }
        let delta = continuity.advance(sampleTime: sampleTime, frames: frames)
        if delta > 0 { gapFrames.wrappingAdd(UInt64(min(delta, Double(UInt32.max))), ordering: .relaxed) }
        if delta < 0 { overlapFrames.wrappingAdd(UInt64(min(-delta, Double(UInt32.max))), ordering: .relaxed) }
        if let pcm {
            hal.record(pcm)
        } else {
            renderErrors.wrappingAdd(1, ordering: .relaxed)
            lastRenderError.store(status, ordering: .relaxed)
        }
    }

    func copiedFailed() { copyFailures.wrappingAdd(1, ordering: .relaxed) }

    func offered(_ outcome: AsyncThrowingStream<CapturedAudio, Error>.Continuation.YieldResult, capacity: Int) {
        switch outcome {
        case .enqueued(let remainingCapacity):
            enqueued.wrappingAdd(1, ordering: .relaxed)
            Self.maximum(maxQueue, UInt32(clamping: capacity - remainingCapacity))
        case .dropped: dropped.wrappingAdd(1, ordering: .relaxed)
        case .terminated: afterFinish.wrappingAdd(1, ordering: .relaxed)
        @unknown default: break
        }
    }

    func pulled() { dequeued.wrappingAdd(1, ordering: .relaxed) }

    func converted(_ status: AVAudioConverterOutputStatus, frames: AVAudioFrameCount) {
        conversions.wrappingAdd(1, ordering: .relaxed)
        if frames == 0 { emptyConversions.wrappingAdd(1, ordering: .relaxed) }
        if status == .error { conversionErrors.wrappingAdd(1, ordering: .relaxed) }
    }

    func forwarded(_ pcm: AVAudioPCMBuffer) { speech.record(pcm) }

    func sample() {
        let now = Self.now()
        let last = lastRenderNS.load(ordering: .relaxed)
        let accepted = enqueued.load(ordering: .relaxed)
        let consumed = dequeued.load(ordering: .relaxed)
        write("audio.sample", [
            "hal": hal.snapshot(), "speech": speech.snapshot(), "hal_epoch": halEpoch.load(ordering: .relaxed),
            "render_errors": renderErrors.load(ordering: .relaxed), "last_render_error": lastRenderError.load(ordering: .relaxed),
            "last_render_ns": last, "max_render_interval_us": maxRenderIntervalUS.exchange(0, ordering: .relaxed),
            "valid_sample_timestamps": validSampleTimestamps.load(ordering: .relaxed),
            "timeline_gap_frames": gapFrames.load(ordering: .relaxed), "timeline_overlap_frames": overlapFrames.load(ordering: .relaxed),
            "copy_failures": copyFailures.load(ordering: .relaxed), "enqueued": accepted, "dequeued": consumed,
            "queue_estimate": accepted > consumed ? accepted - consumed : 0, "queue_high_water": maxQueue.load(ordering: .relaxed),
            "dropped": dropped.load(ordering: .relaxed), "offers_after_finish": afterFinish.load(ordering: .relaxed),
            "conversions": conversions.load(ordering: .relaxed), "empty_conversions": emptyConversions.load(ordering: .relaxed),
            "conversion_errors": conversionErrors.load(ordering: .relaxed),
        ], at: now)
    }

    // The following records are produced only outside the realtime callback.
    func write(_ type: String, _ details: [String: Any] = [:], at stamp: UInt64 = TranscriptionTrace.now()) {
        var record = details
        record["type"] = type
        record["uptime_ns"] = stamp
        writeLock.withLock {
            if !minimal {
                send(record)
            } else if pending.count < limit {
                pending.append(record)
            } else {
                omitted += 1
            }
        }
    }

    func flush() {
        guard minimal else { return }
        writeLock.withLock {
            for record in pending { send(record) }
            pending.removeAll(keepingCapacity: true)
            if omitted > 0 { send(["type": "trace.omitted", "count": omitted, "uptime_ns": Self.now()]) }
            omitted = 0
        }
    }

    private func send(_ record: [String: Any]) {
        guard var line = try? JSONSerialization.data(withJSONObject: record, options: [.sortedKeys]) else { return }
        line.append(10)
        try? output.write(contentsOf: line)
    }
}
