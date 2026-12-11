import AppKit
import CoreAudio
import CoreServices
import Darwin
import Foundation

enum AudioSourceError: LocalizedError {
    case unavailable
    case disconnected
    case permission
    case coreAudio(String, OSStatus)
    case configuration(String)

    var exitCode: Int32 {
        switch self {
        case .unavailable: 75
        case .disconnected: 76
        case .permission: 77
        case .coreAudio, .configuration: 78
        }
    }

    var errorDescription: String? {
        switch self {
        case .unavailable:
            "Selected audio source is unavailable. Play audio in the app, then refresh the source list."
        case .disconnected:
            "Selected audio source disconnected. Reopen the app or select another source, then restart the session."
        case .permission:
            "System audio recording permission was denied. Check System Settings → Privacy & Security → Screen & System Audio Recording."
        case .coreAudio(let operation, let status):
            "\(operation) (OSStatus \(status)). Check the output device and System Audio Recording access."
        case .configuration(let message):
            message
        }
    }

    static func check(_ status: OSStatus, _ operation: String) throws {
        if status == OSStatus(permErr) { throw AudioSourceError.permission }
        if status != noErr { throw AudioSourceError.coreAudio(operation, status) }
    }
}

@available(macOS 14.2, *)
struct AudioSource: Encodable, Sendable {
    struct Member: Encodable, Sendable {
        let pid: pid_t
        let audioObjectId: AudioObjectID
        let name: String
        let bundleId: String?
        let isRunningOutput: Bool
    }

    let id: String
    let name: String
    let bundleId: String?
    var processes: [Member]

    var objects: [AudioObjectID] { processes.map(\.audioObjectId).sorted() }

    struct Snapshot {
        let sources: [AudioSource]
        let runningApps: Set<String>

        func resolve(_ id: String) throws -> AudioSource {
            guard let source = sources.first(where: { $0.id == id }), !source.processes.isEmpty else {
                throw AudioSourceError.unavailable
            }
            return source
        }
    }

    static func checkAvailability(_ id: String) throws {
        if id == "system" {
            let system = AudioObjectID(kAudioObjectSystemObject)
            var address = property(kAudioHardwarePropertyDefaultOutputDevice)
            var device = AudioObjectID(kAudioObjectUnknown)
            var size = UInt32(MemoryLayout<AudioObjectID>.size)
            try AudioSourceError.check(AudioObjectGetPropertyData(system, &address, 0, nil, &size, &device),
                                       "Read default output device")
            guard device != kAudioObjectUnknown else { throw AudioSourceError.unavailable }
        } else {
            _ = try discover().resolve(id)
        }
    }

    static func discover() throws -> Snapshot {
        let apps = NSWorkspace.shared.runningApplications
        let roots = apps.compactMap(AppOwner.init).sorted { $0.path.count < $1.path.count }
        var groups: [String: AudioSource] = [:]
        for object in try audioObjects() {
            guard let pid: pid_t = scalar(object, kAudioProcessPropertyPID), pid > 0, pid != getpid(),
                  let info = processInfo(pid) else { continue }
            let bundle = bundleID(object)
            let executable = path(pid)
            let processApp = apps.first { $0.processIdentifier == pid }
            let name = processApp?.localizedName ?? executable.map { URL(fileURLWithPath: $0).lastPathComponent } ?? "PID \(pid)"
            let member = Member(pid: pid, audioObjectId: object, name: name, bundleId: bundle,
                                isRunningOutput: scalar(object, kAudioProcessPropertyIsRunningOutput, as: UInt32.self) == 1)
            let owner = roots.first { app in
                executable?.hasPrefix(app.path + "/") == true || app.pid == pid
            } ?? ancestor(of: info, apps: roots)
            let id = owner?.id ?? "process:\(pid):\(info.pbi_start_tvsec):\(info.pbi_start_tvusec)"
            groups[id, default: AudioSource(id: id, name: owner?.name ?? name,
                                            bundleId: owner?.bundleId ?? bundle, processes: [])].processes.append(member)
        }
        let sources = groups.values.map { source in
            var source = source
            source.processes.sort { $0.pid == $1.pid ? $0.audioObjectId < $1.audioObjectId : $0.pid < $1.pid }
            return source
        }.sorted {
            let comparison = $0.name.localizedStandardCompare($1.name)
            return comparison == .orderedSame ? $0.id < $1.id : comparison == .orderedAscending
        }
        return Snapshot(sources: sources, runningApps: Set(roots.map(\.id)))
    }

    private struct AppOwner {
        let pid: pid_t
        let name: String
        let bundleId: String
        let path: String
        var id: String { "app:\(bundleId)" }

        init?(_ app: NSRunningApplication) {
            guard let bundle = app.bundleIdentifier, let url = app.bundleURL, url.pathExtension == "app" else { return nil }
            pid = app.processIdentifier
            name = app.localizedName ?? url.deletingPathExtension().lastPathComponent
            bundleId = bundle
            path = url.standardizedFileURL.resolvingSymlinksInPath().path
        }
    }

    private static func ancestor(of info: proc_bsdinfo, apps: [AppOwner]) -> AppOwner? {
        var parent = pid_t(info.pbi_ppid)
        for _ in 0..<12 where parent > 1 {
            if let app = apps.first(where: { $0.pid == parent }) {
                return apps.first { app.path.hasPrefix($0.path + "/") } ?? app
            }
            guard let info = processInfo(parent) else { break }
            parent = pid_t(info.pbi_ppid)
        }
        return nil
    }

    private static func processInfo(_ pid: pid_t) -> proc_bsdinfo? {
        var info = proc_bsdinfo()
        let size = Int32(MemoryLayout<proc_bsdinfo>.size)
        return proc_pidinfo(pid, PROC_PIDTBSDINFO, 0, &info, size) == size ? info : nil
    }

    private static func path(_ pid: pid_t) -> String? {
        var buffer = [CChar](repeating: 0, count: Int(MAXPATHLEN) * 4)
        guard proc_pidpath(pid, &buffer, UInt32(buffer.count)) > 0 else { return nil }
        return URL(fileURLWithPath: String(cString: buffer)).standardizedFileURL.resolvingSymlinksInPath().path
    }

    private static func audioObjects() throws -> [AudioObjectID] {
        let system = AudioObjectID(kAudioObjectSystemObject)
        var address = property(kAudioHardwarePropertyProcessObjectList)
        // The list can grow between the size and data calls.
        for _ in 0..<3 {
            var size: UInt32 = 0
            try AudioSourceError.check(AudioObjectGetPropertyDataSize(system, &address, 0, nil, &size), "Read audio process count")
            guard size > 0 else { return [] }
            var objects = [AudioObjectID](repeating: 0, count: Int(size) / MemoryLayout<AudioObjectID>.size)
            let status = objects.withUnsafeMutableBytes {
                AudioObjectGetPropertyData(system, &address, 0, nil, &size, $0.baseAddress!)
            }
            if status == kAudioHardwareBadPropertySizeError { continue }
            try AudioSourceError.check(status, "Read audio process list")
            return Array(objects.prefix(Int(size) / MemoryLayout<AudioObjectID>.size))
        }
        throw AudioSourceError.coreAudio("Audio process list changed during discovery", kAudioHardwareBadPropertySizeError)
    }

    private static func scalar<T: FixedWidthInteger>(_ object: AudioObjectID, _ selector: AudioObjectPropertySelector,
                                                       as: T.Type = T.self) -> T? {
        var address = property(selector)
        var result: T = 0
        var size = UInt32(MemoryLayout<T>.size)
        return withUnsafeMutableBytes(of: &result) {
            AudioObjectGetPropertyData(object, &address, 0, nil, &size, $0.baseAddress!)
        } == noErr ? result : nil
    }

    private static func bundleID(_ object: AudioObjectID) -> String? {
        var address = property(kAudioProcessPropertyBundleID)
        var result: Unmanaged<CFString>?
        var size = UInt32(MemoryLayout.size(ofValue: result))
        guard AudioObjectGetPropertyData(object, &address, 0, nil, &size, &result) == noErr,
              let value = result?.takeRetainedValue() as String?, !value.isEmpty else { return nil }
        return value
    }

    private static func property(_ selector: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
        AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal,
                                   mElement: kAudioObjectPropertyElementMain)
    }
}
