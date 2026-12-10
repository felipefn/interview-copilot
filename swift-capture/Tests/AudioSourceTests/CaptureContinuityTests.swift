import XCTest
@testable import swift_capture

final class CaptureContinuityTests: XCTestCase {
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
