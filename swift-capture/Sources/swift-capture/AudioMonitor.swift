import AVFoundation
import CoreAudioTypes
import CoreMedia
import Foundation
import ScreenCaptureKit

/// Statistics accumulated for one one-second window of audio capture.
struct AudioStats {
    /// Number of audio sample buffers received in the window.
    let buffers: Int
    /// Total PCM samples seen in the window (all channels).
    let sampleCount: Int
    /// Sum of squares of the normalized (-1...1) samples in the window.
    let sumSquares: Double
    /// Largest absolute normalized sample in the window.
    let peak: Double
    /// Human-readable format of the incoming buffers (e.g. "48000 Hz, 2 ch, float32").
    let format: String
}

/// Consumes the audio sample buffers delivered by an `SCStream` and accumulates
/// per-second statistics (buffer count, RMS energy, peak).
///
/// ScreenCaptureKit's `SCStreamOutput`/`SCStreamDelegate` are Objective-C protocols,
/// so this type must be an `NSObject` subclass.
final class AudioMonitor: NSObject, SCStreamOutput, SCStreamDelegate {
    private let lock = NSLock()

    // Per-second window (reset by `snapshotAndReset`).
    private var windowBuffers = 0
    private var windowSamples = 0
    private var windowSumSquares = 0.0
    private var windowPeak = 0.0

    // Cumulative totals for the whole run.
    private var totalBuffers = 0
    private var totalSamples = 0
    private var totalSumSquares = 0.0
    private var totalPeak = 0.0

    private var formatDescription = ""
    private var isStopped = false
    // Set by `waitUntilStopped`; exactly one of the delegate callback or the
    // cancellation handler picks it up (both take the lock), so it runs at most once.
    private var stoppedHandler: (() -> Void)?

    /// Returns the accumulated one-second window and resets the window accumulators.
    func snapshotAndReset() -> AudioStats {
        lock.lock()
        defer { lock.unlock() }
        let stats = AudioStats(
            buffers: windowBuffers,
            sampleCount: windowSamples,
            sumSquares: windowSumSquares,
            peak: windowPeak,
            format: formatDescription
        )
        windowBuffers = 0
        windowSamples = 0
        windowSumSquares = 0
        windowPeak = 0
        return stats
    }

    /// Cumulative totals for the whole run (used for the final summary line).
    func totals() -> AudioStats {
        lock.lock()
        defer { lock.unlock() }
        return AudioStats(
            buffers: totalBuffers,
            sampleCount: totalSamples,
            sumSquares: totalSumSquares,
            peak: totalPeak,
            format: formatDescription
        )
    }

    /// Resumes exactly once, when the stream has stopped — either because we asked
    /// it to stop or because the system stopped it (e.g. the target app quit).
    ///
    /// It is also cancellation-aware: if the surrounding task is cancelled first
    /// (the user pressed Ctrl+C), it unblocks itself so the surrounding task group
    /// can terminate instead of waiting on a continuation that would never resume.
    func waitUntilStopped() async {
        await withTaskCancellationHandler {
            await withCheckedContinuation { (continuation: CheckedContinuation<Void, Never>) in
                lock.lock()
                if isStopped || Task.isCancelled {
                    lock.unlock()
                    continuation.resume()
                    return
                }
                stoppedHandler = { continuation.resume() }
                lock.unlock()
            }
        } onCancel: {
            lock.lock()
            let handler = stoppedHandler
            stoppedHandler = nil
            lock.unlock()
            handler?()
        }
    }

    /// True once the stream has reported its end (clean stop or error).
    var hasStopped: Bool {
        lock.lock()
        defer { lock.unlock() }
        return isStopped
    }

    func setFormat(_ format: String) {
        lock.lock()
        formatDescription = format
        lock.unlock()
    }

    /// Measures the planar Float32 PCM rendered by the HAL input unit.
    func recordSystemAudio(_ pcm: AVAudioPCMBuffer) {
        guard let channels = pcm.floatChannelData else { return }
        let frames = Int(pcm.frameLength)
        let channelCount = Int(pcm.format.channelCount)
        var sumSquares = 0.0
        var peak = 0.0
        for channel in 0..<channelCount {
            let data = channels[channel]
            for frame in 0..<frames {
                let value = Double(data[frame])
                sumSquares += value * value
                peak = max(peak, abs(value))
            }
        }
        recordBuffer(samples: frames * channelCount, sumSquares: sumSquares, peak: peak)
    }

    private func recordBuffer(samples: Int = 0, sumSquares: Double = 0, peak: Double = 0, format: String? = nil) {
        lock.lock()
        windowBuffers += 1
        windowSamples += samples
        windowSumSquares += sumSquares
        windowPeak = max(windowPeak, peak)
        totalBuffers += 1
        totalSamples += samples
        totalSumSquares += sumSquares
        totalPeak = max(totalPeak, peak)
        if let format { formatDescription = format }
        lock.unlock()
    }

    // MARK: - SCStreamOutput

    func stream(_ stream: SCStream, didOutput sampleBuffer: CMSampleBuffer, ofType type: SCStreamOutputType) {
        guard type == .audio else { return }

        var sumSquares = 0.0
        var samples = 0
        var peak = 0.0
        guard let description = CMSampleBufferGetFormatDescription(sampleBuffer) else {
            recordBuffer(format: "no format description")
            return
        }
        let subtype = CMFormatDescriptionGetMediaSubType(description)
        guard subtype == kAudioFormatLinearPCM,
              let asbd = CMAudioFormatDescriptionGetStreamBasicDescription(description) else {
            recordBuffer(format: String(format: "unrecognized (0x%08X)", subtype))
            return
        }

        let isFloat = (asbd.pointee.mFormatFlags & kAudioFormatFlagIsFloat) != 0
        let bits = Int(asbd.pointee.mBitsPerChannel)
        let bytesPerSample = max(bits / 8, 1)

        do {
            try sampleBuffer.withAudioBufferList(
                flags: .audioBufferListAssure16ByteAlignment
            ) { audioBufferList, _ in
                for buffer in audioBufferList {
                    guard let data = buffer.mData else { continue }
                    let count = Int(buffer.mDataByteSize) / bytesPerSample

                    if isFloat && bits == 32 {
                        let pointer = UnsafeRawPointer(data).assumingMemoryBound(to: Float.self)
                        for i in 0..<count {
                            let value = Double(pointer[i])
                            sumSquares += value * value
                            if abs(value) > peak { peak = abs(value) }
                            samples += 1
                        }
                    } else if bits == 16 {
                        let pointer = UnsafeRawPointer(data).assumingMemoryBound(to: Int16.self)
                        for i in 0..<count {
                            let value = Double(pointer[i]) / 32768.0
                            sumSquares += value * value
                            if abs(value) > peak { peak = abs(value) }
                            samples += 1
                        }
                    } else if bits == 32 {
                        let pointer = UnsafeRawPointer(data).assumingMemoryBound(to: Int32.self)
                        for i in 0..<count {
                            let value = Double(pointer[i]) / 2_147_483_648.0
                            sumSquares += value * value
                            if abs(value) > peak { peak = abs(value) }
                            samples += 1
                        }
                    } else if bits == 8 {
                        let pointer = UnsafeRawPointer(data).assumingMemoryBound(to: Int8.self)
                        for i in 0..<count {
                            let value = Double(pointer[i]) / 128.0
                            sumSquares += value * value
                            if abs(value) > peak { peak = abs(value) }
                            samples += 1
                        }
                    }
                    // Unrecognized sample format: the buffer is still counted below,
                    // but no energy is accumulated for it.
                }
            }
        } catch {
            recordBuffer(format: "data unavailable (\(error.localizedDescription))")
            return
        }

        let encoding = isFloat ? "float" : "int"
        let format = "\(Int(asbd.pointee.mSampleRate)) Hz, \(asbd.pointee.mChannelsPerFrame) ch, \(encoding)\(bits)"

        recordBuffer(samples: samples, sumSquares: sumSquares, peak: peak, format: format)
    }

    // MARK: - SCStreamDelegate

    func stream(_ stream: SCStream, didStopWithError error: any Error) {
        lock.lock()
        let handler = stoppedHandler
        stoppedHandler = nil
        isStopped = true
        lock.unlock()

        SwiftCapture.stderr("Capture stopped by the system: \(error.localizedDescription)\n")
        handler?()
    }
}

/// Thread-safe exactly-once trigger used to resume a continuation from code that
/// lives in a different scope (a dispatch event handler or a cancellation handler)
/// than the `withCheckedContinuation` body. Resuming a `CheckedContinuation` twice
/// would crash the process, so this funnels both paths through a single lock.
final class OnceResumer: @unchecked Sendable {
    private let lock = NSLock()
    private var action: (() -> Void)?
    private var fired = false

    /// Registers the resume action. If `fire()` already ran (the surrounding task
    /// was cancelled before the continuation body executed), fires immediately.
    func install(_ action: @escaping () -> Void) {
        lock.lock()
        defer { lock.unlock() }
        self.action = action
        if fired {
            self.action?()
            self.action = nil
        }
    }

    @discardableResult
    func fire() -> Bool {
        lock.lock()
        defer { lock.unlock() }
        guard !fired else { return false }
        fired = true
        action?()
        action = nil
        return true
    }
}
