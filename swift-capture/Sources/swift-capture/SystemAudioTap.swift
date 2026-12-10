// Adapted from Sources/Cicada/SystemAudioTap.swift in Cicada by wquguru and contributors.
// https://github.com/wquguru/cicada
// Modified for Interview Copilot to deliver stereo PCM to the CLI audio monitor.
// SPDX-License-Identifier: Apache-2.0
// See LICENSES/Apache-2.0.txt for the license text.

import AVFoundation
import AudioToolbox
import CoreAudio
import Foundation

@available(macOS 14.2, *)
final class SystemAudioTap: @unchecked Sendable {
    typealias RenderObserver = (AVAudioPCMBuffer?, AudioTimeStamp, UInt32, OSStatus) -> Void
    private let onAudio: (AVAudioPCMBuffer) -> Void
    private let onRender: RenderObserver?
    private let onUnitStart: (() -> Void)?
    private var tapID = AudioObjectID(kAudioObjectUnknown)
    private var aggregateID = AudioObjectID(kAudioObjectUnknown)
    private var audioUnit: AudioUnit?
    private var renderBuffer: AVAudioPCMBuffer?
    // Control operations are serialized. HAL is stopped before replacing callback resources.
    private let control = NSLock()
    private var running = false

    init(onRender: RenderObserver? = nil, onUnitStart: (() -> Void)? = nil,
         onAudio: @escaping (AVAudioPCMBuffer) -> Void) {
        self.onAudio = onAudio
        self.onRender = onRender
        self.onUnitStart = onUnitStart
    }

    func start(source: AudioSource? = nil) throws -> AVAudioFormat {
        try control.withLock {
            running = false
            releaseResources()
            let format = try open(processes: source?.objects)
            running = true
            return format
        }
    }

    private func open(processes: [AudioObjectID]?) throws -> AVAudioFormat {
        do {
            let physicalInputChannels = try createAggregate(processes: processes)
            return try startHALInput(skipping: physicalInputChannels)
        } catch {
            releaseResources()
            throw error
        }
    }

    func maintain(_ selected: AudioSource, format: AVAudioFormat) async throws {
        var current = selected.objects
        var missingSince: ContinuousClock.Instant?
        while !Task.isCancelled {
            do { try await Task.sleep(nanoseconds: 350_000_000) } catch is CancellationError { return }
            guard control.withLock({ running }) else { return }
            let snapshot = try AudioSource.discover()
            let updated = snapshot.sources.first(where: { $0.id == selected.id })?.objects ?? []
            if updated != current {
                try control.withLock {
                    guard running else { return }
                    releaseResources()
                    if !updated.isEmpty, try open(processes: updated) != format {
                        releaseResources()
                        throw AudioSourceError.configuration("Audio format changed. Restart the session with the selected source.")
                    }
                }
                current = updated
            }
            if !updated.isEmpty || snapshot.runningApps.contains(selected.id) {
                missingSince = nil
            } else if selected.id.hasPrefix("process:") {
                throw AudioSourceError.disconnected
            } else {
                let now = ContinuousClock.now
                if let missingSince {
                    if missingSince.duration(to: now) >= .seconds(4) { throw AudioSourceError.disconnected }
                } else {
                    missingSince = now
                    SwiftCapture.stderr("Selected audio app disconnected. Waiting briefly for it to reopen.\n")
                }
            }
        }
    }

    private func createAggregate(processes: [AudioObjectID]?) throws -> UInt32 {
        var address = Self.address(kAudioHardwarePropertyDefaultOutputDevice)
        var output = AudioObjectID(kAudioObjectUnknown)
        var size = UInt32(MemoryLayout<AudioObjectID>.size)
        try Self.check(AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &address, 0, nil, &size, &output),
                       "Read default output device")
        guard output != kAudioObjectUnknown else { throw AudioSourceError.configuration("No default output device is available") }

        address = Self.address(kAudioDevicePropertyDeviceUID)
        var uid: Unmanaged<CFString>?
        size = UInt32(MemoryLayout<Unmanaged<CFString>?>.size)
        try Self.check(AudioObjectGetPropertyData(output, &address, 0, nil, &size, &uid), "Read output device UID")
        guard let outputUID = uid?.takeRetainedValue() else { throw AudioSourceError.configuration("No output device UID is available") }
        let physicalInputChannels = try Self.inputChannels(of: output)

        let description: CATapDescription
        if let processes {
            guard !processes.isEmpty else { throw AudioSourceError.unavailable }
            description = CATapDescription(stereoMixdownOfProcesses: processes)
        } else {
            let process = Self.ownProcessObject()
            description = CATapDescription(stereoGlobalTapButExcludeProcesses: process.map { [$0] } ?? [])
        }
        description.name = "Interview Copilot Audio"
        description.isPrivate = true
        description.muteBehavior = .unmuted

        try Self.check(AudioHardwareCreateProcessTap(description, &tapID), "Create system audio process tap")

        let aggregate: [String: Any] = [
            kAudioAggregateDeviceNameKey: "Interview Copilot Tap",
            kAudioAggregateDeviceUIDKey: "interview-copilot.tap.\(UUID().uuidString)",
            kAudioAggregateDeviceMainSubDeviceKey: outputUID,
            kAudioAggregateDeviceIsPrivateKey: true,
            kAudioAggregateDeviceIsStackedKey: false,
            // Start the input even when all tapped processes are silent.
            kAudioAggregateDeviceTapAutoStartKey: false,
            kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: outputUID]],
            kAudioAggregateDeviceTapListKey: [[
                kAudioSubTapUIDKey: description.uuid.uuidString,
                kAudioSubTapDriftCompensationKey: true,
            ]],
        ]
        try Self.check(AudioHardwareCreateAggregateDevice(aggregate as CFDictionary, &aggregateID),
                       "Create private audio aggregate device")
        return physicalInputChannels
    }

    private func startHALInput(skipping physicalInputChannels: UInt32) throws -> AVAudioFormat {
        var component = AudioComponentDescription(
            componentType: kAudioUnitType_Output,
            componentSubType: kAudioUnitSubType_HALOutput,
            componentManufacturer: kAudioUnitManufacturer_Apple,
            componentFlags: 0,
            componentFlagsMask: 0
        )
        guard let hal = AudioComponentFindNext(nil, &component) else { throw AudioSourceError.configuration("HAL Audio Unit is unavailable") }
        try Self.check(AudioComponentInstanceNew(hal, &audioUnit), "Create HAL Audio Unit")
        guard let unit = audioUnit else { throw AudioSourceError.configuration("HAL Audio Unit is unavailable") }

        let inputBus: AudioUnitElement = 1
        let outputBus: AudioUnitElement = 0
        var enableIO: UInt32 = 1
        let ioSize = UInt32(MemoryLayout<UInt32>.size)
        try Self.check(AudioUnitSetProperty(unit, kAudioOutputUnitProperty_EnableIO, kAudioUnitScope_Input, inputBus,
                                           &enableIO, ioSize), "Enable HAL input")
        enableIO = 0
        try Self.check(AudioUnitSetProperty(unit, kAudioOutputUnitProperty_EnableIO, kAudioUnitScope_Output, outputBus,
                                           &enableIO, ioSize), "Disable HAL output")

        var device = aggregateID
        try Self.check(AudioUnitSetProperty(unit, kAudioOutputUnitProperty_CurrentDevice, kAudioUnitScope_Global, 0,
                                           &device, UInt32(MemoryLayout<AudioObjectID>.size)), "Connect HAL to aggregate device")

        var hardware = AudioStreamBasicDescription()
        var formatSize = UInt32(MemoryLayout<AudioStreamBasicDescription>.size)
        try Self.check(AudioUnitGetProperty(unit, kAudioUnitProperty_StreamFormat, kAudioUnitScope_Input, inputBus,
                                           &hardware, &formatSize), "Read aggregate input format")
        guard hardware.mSampleRate > 0, hardware.mChannelsPerFrame == physicalInputChannels + 2,
              let format = AVAudioFormat(commonFormat: .pcmFormatFloat32, sampleRate: hardware.mSampleRate,
                                         channels: 2, interleaved: false) else {
            throw AudioSourceError.configuration("Aggregate input does not match the expected physical channels and stereo tap")
        }

        var client = format.streamDescription.pointee
        try Self.check(AudioUnitSetProperty(unit, kAudioUnitProperty_StreamFormat, kAudioUnitScope_Output, inputBus,
                                           &client, formatSize), "Set HAL client format")

        // The aggregate exposes the stereo tap after any physical input channels.
        if physicalInputChannels > 0 {
            let firstTapChannel = Int32(physicalInputChannels)
            let map: [Int32] = [firstTapChannel, firstTapChannel + 1]
            try map.withUnsafeBytes { bytes in
                try Self.check(AudioUnitSetProperty(unit, kAudioOutputUnitProperty_ChannelMap, kAudioUnitScope_Output,
                                                   inputBus, bytes.baseAddress, UInt32(bytes.count)), "Select tap channels")
            }
        }

        var callback = AURenderCallbackStruct(
            inputProc: { context, flags, timestamp, bus, frames, _ in
                let tap = Unmanaged<SystemAudioTap>.fromOpaque(context).takeUnretainedValue()
                return tap.render(flags: flags, timestamp: timestamp, bus: bus, frames: frames)
            },
            inputProcRefCon: Unmanaged.passUnretained(self).toOpaque()
        )
        try Self.check(AudioUnitSetProperty(unit, kAudioOutputUnitProperty_SetInputCallback, kAudioUnitScope_Global, 0,
                                           &callback, UInt32(MemoryLayout<AURenderCallbackStruct>.size)), "Set HAL input callback")
        try Self.check(AudioUnitInitialize(unit), "Initialize HAL Audio Unit")

        var maxFrames: UInt32 = 0
        var maxFramesSize = ioSize
        try Self.check(AudioUnitGetProperty(unit, kAudioUnitProperty_MaximumFramesPerSlice, kAudioUnitScope_Global, 0,
                                           &maxFrames, &maxFramesSize), "Read HAL render capacity")
        guard let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: max(maxFrames, 4096)) else {
            throw AudioSourceError.configuration("Could not allocate the HAL render buffer")
        }
        renderBuffer = buffer

        onUnitStart?()
        try Self.check(AudioOutputUnitStart(unit), "Start system audio capture")
        return format
    }

    private func render(flags: UnsafeMutablePointer<AudioUnitRenderActionFlags>,
                        timestamp: UnsafePointer<AudioTimeStamp>, bus: AudioUnitElement, frames: UInt32) -> OSStatus {
        guard let unit = audioUnit, let buffer = renderBuffer else {
            onRender?(nil, timestamp.pointee, frames, kAudioUnitErr_Uninitialized)
            return kAudioUnitErr_Uninitialized
        }
        guard frames <= buffer.frameCapacity else {
            onRender?(nil, timestamp.pointee, frames, kAudioUnitErr_TooManyFramesToProcess)
            return kAudioUnitErr_TooManyFramesToProcess
        }

        buffer.frameLength = frames
        let status = AudioUnitRender(unit, flags, timestamp, bus, frames, buffer.mutableAudioBufferList)
        onRender?(status == noErr ? buffer : nil, timestamp.pointee, frames, status)
        if status == noErr { onAudio(buffer) }
        return status
    }

    func stop() {
        control.withLock {
            running = false
            releaseResources()
        }
    }

    private func releaseResources() {
        if let unit = audioUnit {
            AudioOutputUnitStop(unit)
            AudioUnitUninitialize(unit)
            AudioComponentInstanceDispose(unit)
            audioUnit = nil
        }
        renderBuffer = nil
        if aggregateID != kAudioObjectUnknown {
            let status = AudioHardwareDestroyAggregateDevice(aggregateID)
            if status != noErr { SwiftCapture.stderr("Could not release the audio aggregate (OSStatus \(status)).\n") }
            aggregateID = kAudioObjectUnknown
        }
        if tapID != kAudioObjectUnknown {
            let status = AudioHardwareDestroyProcessTap(tapID)
            if status != noErr { SwiftCapture.stderr("Could not release the audio tap (OSStatus \(status)).\n") }
            tapID = kAudioObjectUnknown
        }
    }

    deinit { stop() }

    private static func inputChannels(of device: AudioObjectID) throws -> UInt32 {
        var address = AudioObjectPropertyAddress(mSelector: kAudioDevicePropertyStreamConfiguration,
                                                 mScope: kAudioDevicePropertyScopeInput,
                                                 mElement: kAudioObjectPropertyElementMain)
        guard AudioObjectHasProperty(device, &address) else { return 0 }
        var size: UInt32 = 0
        try check(AudioObjectGetPropertyDataSize(device, &address, 0, nil, &size), "Read output device input layout size")
        guard size > 0 else { return 0 }
        let data = UnsafeMutableRawPointer.allocate(byteCount: max(Int(size), MemoryLayout<AudioBufferList>.size),
                                                    alignment: MemoryLayout<AudioBufferList>.alignment)
        defer { data.deallocate() }
        try check(AudioObjectGetPropertyData(device, &address, 0, nil, &size, data), "Read output device input layout")
        let buffers = UnsafeMutableAudioBufferListPointer(data.assumingMemoryBound(to: AudioBufferList.self))
        return buffers.reduce(0) { $0 + $1.mNumberChannels }
    }

    private static func ownProcessObject() -> AudioObjectID? {
        var pid = getpid()
        var process = AudioObjectID(kAudioObjectUnknown)
        var size = UInt32(MemoryLayout<AudioObjectID>.size)
        var address = address(kAudioHardwarePropertyTranslatePIDToProcessObject)
        let status = AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &address,
                                                UInt32(MemoryLayout<pid_t>.size), &pid, &size, &process)
        return status == noErr && process != kAudioObjectUnknown ? process : nil
    }

    private static func address(_ selector: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
        AudioObjectPropertyAddress(mSelector: selector, mScope: kAudioObjectPropertyScopeGlobal,
                                   mElement: kAudioObjectPropertyElementMain)
    }

    private static func check(_ status: OSStatus, _ operation: String) throws {
        try AudioSourceError.check(status, operation)
    }
}
