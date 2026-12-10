import CoreAudio
import CoreServices
import XCTest
@testable import swift_capture

final class AudioSourceTests: XCTestCase {
    func testUnavailableAudioSourceCannotBeResolved() throws {
        guard #available(macOS 14.2, *) else { throw XCTSkip("Core Audio process taps require macOS 14.2") }
        let missing = AudioSource(id: "app:org.example.player", name: "Player", bundleId: "org.example.player", processes: [])
        let catalog = AudioSource.Snapshot(sources: [missing], runningApps: [missing.id])
        for id in [missing.id, "app:org.example.other"] {
            XCTAssertThrowsError(try catalog.resolve(id)) { error in
                XCTAssertEqual((error as? AudioSourceError)?.exitCode, 75)
            }
        }
    }

    func testSelectionUsesOnlyAudioObjectsOfTheChosenApplication() throws {
        guard #available(macOS 14.2, *) else { throw XCTSkip("Core Audio process taps require macOS 14.2") }
        let helper = AudioSource.Member(pid: 62, audioObjectId: 300, name: "Helper", bundleId: nil, isRunningOutput: true)
        let app = AudioSource.Member(pid: 60, audioObjectId: 280, name: "Player", bundleId: "org.example.player", isRunningOutput: false)
        let player = AudioSource(id: "app:org.example.player", name: "Player", bundleId: "org.example.player", processes: [helper, app])
        let elsewhere = AudioSource.Member(pid: 90, audioObjectId: 400, name: "Other", bundleId: nil, isRunningOutput: true)
        let other = AudioSource(id: "process:90:12:34", name: "Other", bundleId: nil, processes: [elsewhere])
        let catalog = AudioSource.Snapshot(sources: [player, other], runningApps: [player.id])
        XCTAssertEqual(try catalog.resolve(player.id).objects, [280, 300])
    }

    func testExplicitPermissionDenialIsDistinctFromOtherCoreAudioErrors() {
        XCTAssertThrowsError(try AudioSourceError.check(OSStatus(permErr), "Open capture")) { error in
            XCTAssertEqual((error as? AudioSourceError)?.exitCode, 77)
        }
        XCTAssertThrowsError(try AudioSourceError.check(kAudioHardwareBadObjectError, "Open capture")) { error in
            XCTAssertEqual((error as? AudioSourceError)?.exitCode, 78)
        }
    }
}
