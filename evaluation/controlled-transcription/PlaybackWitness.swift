import Accelerate
import AVFoundation
import CoreAudio
import Darwin
import Foundation
import Synchronization

private final class RenderWitness: Sendable {
    let frames = Atomic<UInt64>(0)
    let samples = Atomic<UInt64>(0)
    let energy = Atomic<UInt64>(0)
    let firstSignal = Atomic<UInt64>(0)
    let lastSignal = Atomic<UInt64>(0)

    func count(_ buffer: AVAudioPCMBuffer) {
        guard let channels = buffer.floatChannelData, buffer.frameLength > 0 else { return }
        var squares = 0.0
        for channel in 0..<Int(buffer.format.channelCount) {
            var power: Float = 0
            vDSP_svesq(channels[channel], buffer.stride, &power, vDSP_Length(buffer.frameLength))
            squares += Double(power)
        }
        let count = UInt64(buffer.frameLength) * UInt64(buffer.format.channelCount)
        frames.wrappingAdd(UInt64(buffer.frameLength), ordering: .relaxed)
        samples.wrappingAdd(count, ordering: .relaxed)
        guard squares.isFinite, squares >= 0 else { return }
        energy.wrappingAdd(UInt64((squares * 16_777_216).rounded()), ordering: .relaxed)
        if squares > Double(count) * 0.00000001 {
            let now = clock_gettime_nsec_np(CLOCK_UPTIME_RAW)
            _ = firstSignal.compareExchange(expected: 0, desired: now, ordering: .relaxed)
            lastSignal.store(now, ordering: .relaxed)
        }
    }
}

@main
struct PlaybackWitness {
    static func main() async throws {
        guard CommandLine.arguments.count == 2 else { throw Failure.missingFixture }
        let file = try AVAudioFile(forReading: URL(fileURLWithPath: CommandLine.arguments[1]))
        let engine = AVAudioEngine()
        let player = AVAudioPlayerNode()
        let witness = RenderWitness()
        let mixer = engine.mainMixerNode
        engine.attach(player)
        engine.connect(player, to: mixer, format: file.processingFormat)
        player.volume = 1.0
        mixer.installTap(onBus: 0, bufferSize: 512, format: nil) { @Sendable buffer, _ in
            witness.count(buffer)
        }
        defer {
            mixer.removeTap(onBus: 0)
            engine.stop()
        }
        try engine.start()
        let device = defaultDevice()
        await withCheckedContinuation { (done: CheckedContinuation<Void, Never>) in
            player.scheduleFile(file, at: nil, completionCallbackType: .dataPlayedBack) { @Sendable _ in
                done.resume()
            }
            player.play()
        }
        let samples = witness.samples.load(ordering: .relaxed)
        let energy = witness.energy.load(ordering: .relaxed)
        let row: [String: Any] = [
            "rendered_frames": witness.frames.load(ordering: .relaxed),
            "rms": samples > 0 ? sqrt(Double(energy) / 16_777_216 / Double(samples)) : 0,
            "signal_start_ns": witness.firstSignal.load(ordering: .relaxed),
            "signal_end_ns": witness.lastSignal.load(ordering: .relaxed),
            "played_back_ns": clock_gettime_nsec_np(CLOCK_UPTIME_RAW),
            "output_device": device, "output_device_after": defaultDevice(), "player_volume": player.volume,
        ]
        let data = try JSONSerialization.data(withJSONObject: row, options: [.sortedKeys])
        FileHandle.standardOutput.write(data + Data([10]))
    }

    private static func defaultDevice() -> AudioObjectID {
        var address = AudioObjectPropertyAddress(mSelector: kAudioHardwarePropertyDefaultOutputDevice,
                                                 mScope: kAudioObjectPropertyScopeGlobal,
                                                 mElement: kAudioObjectPropertyElementMain)
        var id = AudioObjectID(kAudioObjectUnknown)
        var size = UInt32(MemoryLayout<AudioObjectID>.size)
        _ = AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &size, &id)
        return id
    }

    enum Failure: Error { case missingFixture }
}
