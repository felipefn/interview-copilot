import AVFoundation
import CoreAudio
import XCTest
@testable import swift_capture

final class CaptureContinuityTests: XCTestCase {
    func testMinimalTraceBuffersMeasurementsAndPreservesRMSEnergy() throws {
        guard #available(macOS 26, *) else { throw XCTSkip("SpeechAnalyzer requires macOS 26") }
        let file = FileManager.default.temporaryDirectory.appending(path: "ic-trace-\(UUID()).jsonl")
        try Data().write(to: file)
        defer { try? FileManager.default.removeItem(at: file) }
        let handle = try FileHandle(forWritingTo: file)
        defer { try? handle.close() }
        let trace = TranscriptionTrace(output: handle, minimal: true)
        let format = try XCTUnwrap(AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: 48_000,
                                                 channels: 1, interleaved: false))
        let pcm = try XCTUnwrap(AVAudioPCMBuffer(pcmFormat: format, frameCapacity: 4))
        pcm.frameLength = 4
        let samples = try XCTUnwrap(pcm.floatChannelData)[0]
        for index in 0..<4 { samples[index] = index.isMultiple(of: 2) ? 0.5 : -0.5 }
        var stamp = AudioTimeStamp()
        stamp.mFlags = .sampleTimeValid
        trace.rendered(pcm, stamp: stamp, frames: 4, status: noErr)
        trace.forwarded(pcm)
        trace.sample()
        XCTAssertTrue(try Data(contentsOf: file).isEmpty)

        trace.flush()
        let line = try XCTUnwrap(Data(contentsOf: file).split(separator: 10).first)
        let record = try XCTUnwrap(JSONSerialization.jsonObject(with: Data(line)) as? [String: Any])
        for stage in ["hal", "speech"] {
            let counters = try XCTUnwrap(record[stage] as? [String: NSNumber])
            XCTAssertEqual(counters["frames"]?.intValue, 4)
            XCTAssertEqual(counters["samples_measured"]?.intValue, 4)
            XCTAssertEqual(counters["energy_q24"]?.intValue, 16_777_216)
            XCTAssertEqual(counters["peak"]?.intValue, 0)
        }
    }

    func testCountsGapsAndOverlapsInFrames() {
        var clock = CaptureContinuity()
        XCTAssertEqual(clock.advance(sampleTime: 0, frames: 480), 0)
        XCTAssertEqual(clock.advance(sampleTime: 480, frames: 480), 0)
        XCTAssertEqual(clock.advance(sampleTime: 1440, frames: 480), 480)
        XCTAssertEqual(clock.advance(sampleTime: 1680, frames: 480), -240)
    }

    func testInvalidTimestampsBreakTheContinuityComparison() {
        var clock = CaptureContinuity()
        XCTAssertEqual(clock.advance(sampleTime: 100, frames: 40), 0)
        XCTAssertEqual(clock.advance(sampleTime: 140.4, frames: 40), 0)
        XCTAssertEqual(clock.advance(sampleTime: .nan, frames: 40), 0)
        XCTAssertEqual(clock.advance(sampleTime: 5_000, frames: 40), 0)
    }
}
