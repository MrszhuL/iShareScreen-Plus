// Session-only receiver. stdin is mono signed 16-bit little-endian PCM at 24 kHz.
// An AUHAL output is pinned to BlackHole's device ID. No default device is used.
import Foundation
import AudioToolbox
import CoreAudio

func blackHole() -> AudioDeviceID? {
    let uid = "BlackHole2ch_UID" as CFString
    var key = AudioObjectPropertyAddress(mSelector:kAudioHardwarePropertyTranslateUIDToDevice,
        mScope:kAudioObjectPropertyScopeGlobal, mElement:kAudioObjectPropertyElementMain)
    var id = AudioDeviceID(kAudioObjectUnknown)
    var n = UInt32(MemoryLayout.size(ofValue:id))
    return withExtendedLifetime(uid) {
        var ref = Unmanaged.passUnretained(uid)
        let status = AudioObjectGetPropertyData(AudioObjectID(kAudioObjectSystemObject), &key,
            UInt32(MemoryLayout.size(ofValue:ref)), &ref, &n, &id)
        return status == noErr ? id : nil
    }
}

func rate(_ id: AudioDeviceID) -> Double {
    var key = AudioObjectPropertyAddress(mSelector:kAudioDevicePropertyDeviceIsAlive,
        mScope:kAudioObjectPropertyScopeGlobal, mElement:kAudioObjectPropertyElementMain)
    var alive: UInt32 = 0, n = UInt32(MemoryLayout<UInt32>.size)
    guard AudioObjectGetPropertyData(id, &key, 0, nil, &n, &alive) == noErr, alive != 0 else {return 0}
    key.mSelector = kAudioDevicePropertyNominalSampleRate
    var hz = 0.0
    n = UInt32(MemoryLayout<Double>.size)
    return AudioObjectGetPropertyData(id, &key, 0, nil, &n, &hz) == noErr ? hz : 0
}

// Keep at most 100 ms. Start with 40 ms after an underrun. Never block the
// audio callback on the SSH reader, and never allocate buffers in the callback.
final class Voice {
    let lock = NSLock()
    let step: Double
    var pcm = [Int16](repeating:0, count:2400)
    var head = 0, count = 0
    var fraction = 0.0
    var priming = true
    private var played = false, audible = false
    init(_ hz: Double) { step = 24000 / hz }

    func push(_ block: [Int16]) {
        lock.lock()
        defer { lock.unlock() }
        let skip = max(0, count + block.count - pcm.count)
        head = (head + skip) % pcm.count
        count -= skip
        var pos = (head + count) % pcm.count
        for sample in block {
            pcm[pos] = sample
            pos = (pos + 1) % pcm.count
        }
        count += block.count
    }

    func render(_ dst: UnsafeMutablePointer<Float>, _ frames: Int) {
        memset(dst, 0, frames * 8)
        guard lock.try() else {return}
        defer { lock.unlock() }
        if priming && count < 960 {return}
        priming = false
        let before = count
        var signal = audible
        for i in 0..<frames {
            if count == 0 { priming = true; fraction = 0; break }
            let a = Float(pcm[head])
            let b = count > 1 ? Float(pcm[(head + 1) % pcm.count]) : a
            let value = (a + Float(fraction) * (b - a)) / 32768
            dst[2*i] = value
            dst[2*i+1] = value
            if !signal && abs(value) >= 0.001 { signal = true }
            fraction += step
            let move = Int(fraction)
            fraction -= Double(move)
            let consumed = min(count, move)
            head = (head + consumed) % pcm.count
            count -= consumed
        }
        audible = signal
        if count < before { played = true }
    }

    // Only acknowledge PCM consumed by the output callback. Silence generated
    // while priming, underrunning or missing the lock isn't playback.
    func takePlayback() -> Bool? {
        lock.lock()
        defer { lock.unlock() }
        guard played else { return nil }
        let signal = audible
        played = false
        audible = false
        return signal
    }
}

func receive(_ valid: () -> Bool, _ voice: Voice) -> Bool {
    var poller = pollfd(fd:STDIN_FILENO, events:Int16(POLLIN), revents:0)
    var block = [Int16](repeating:0, count:480)
    var filled = 0
    var deadline = ProcessInfo.processInfo.systemUptime + 90
    var nextCheck = 0.0
    var nextReport = Double.infinity
    while true {
        let now = ProcessInfo.processInfo.systemUptime
        if now >= deadline {return false}
        if now >= nextCheck {
            guard valid() else {return false}
            nextCheck = now + 0.25
        }
        if now >= nextReport, let signal = voice.takePlayback() {
            print(signal ? "PLAY" : "QUIET")
            fflush(stdout)
            nextReport = now + 0.5
        }
        // Check promptly for the first callback even if the next packet stalls.
        let wait = Int32(min(250, max(10, (nextReport - now) * 1000)))
        let result = poll(&poller, 1, wait)
        if result == 0 || (result < 0 && errno == EINTR) {continue}
        if result < 0 {return false}
        let n = block.withUnsafeMutableBytes { buf in
            read(STDIN_FILENO, buf.baseAddress!.advanced(by:filled), buf.count - filled)
        }
        if n == 0 {return true}
        if n < 0 {
            if errno == EINTR {continue}
            return false
        }
        deadline = now + 5
        filled += n
        if filled == 960 {
            voice.push(block)
            if nextReport == .infinity { nextReport = 0 }
            filled = 0
        }
    }
}

// Use a process-private output so that the microphone stream is not an
// ordinary playback client on Siri's default output. Its sole member is
// BlackHole. Never change either default device or open a physical input.
func routedOnlyToBlackHole(_ id: AudioDeviceID, _ target: AudioDeviceID) -> Bool {
    var key = AudioObjectPropertyAddress(mSelector:kAudioAggregateDevicePropertyActiveSubDeviceList,
        mScope:kAudioObjectPropertyScopeGlobal, mElement:kAudioObjectPropertyElementMain)
    var n = UInt32(MemoryLayout<AudioDeviceID>.size)
    var sub = AudioDeviceID(kAudioObjectUnknown)
    return AudioObjectGetPropertyData(id, &key, 0, nil, &n, &sub) == noErr
        && n == MemoryLayout<AudioDeviceID>.size && sub == target
}

// Siri can reduce the default BlackHole output to zero while listening.
// A client with its own near-unity duck request preserves its own signal.
// Resolve the optional CoreAudio SPI at runtime, only for the pinned virtual
// device. No default, mixer volume or persistent preference is written.
typealias Duck = @convention(c) (AudioDeviceID, Float32, UnsafePointer<AudioTimeStamp>?, Float32) -> OSStatus

func holdVoiceLevel(_ id: AudioDeviceID) -> Duck? {
    guard id != kAudioObjectUnknown, blackHole() == id,
          let address = dlsym(UnsafeMutableRawPointer(bitPattern:-2), "AudioDeviceDuck") else {return nil}
    let request = unsafeBitCast(address, to: Duck.self)
    return request(id, 0.99999, nil, 0) == noErr ? request : nil
}

func run() -> Int32 {
    guard let target = blackHole() else {return 1}
    guard target != kAudioObjectUnknown else {print("NO_DEVICE"); return 2}
    let member = "BlackHole2ch_UID"
    let config: [String:Any] = [
        kAudioAggregateDeviceNameKey: "iShareScreen Plus Voice",
        kAudioAggregateDeviceUIDKey: "iShareScreen.Mic." + UUID().uuidString,
        kAudioAggregateDeviceIsPrivateKey: 1,
        kAudioAggregateDeviceMainSubDeviceKey: member,
        kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey:member]]
    ]
    var route = AudioDeviceID(kAudioObjectUnknown)
    if AudioHardwareCreateAggregateDevice(config as CFDictionary, &route) == noErr,
       route != kAudioObjectUnknown, route != target {
        defer { AudioHardwareDestroyAggregateDevice(route) }
        for _ in 0..<35 {
            if routedOnlyToBlackHole(route, target) && rate(route) > 0 {
                let result = stream(route, target)
                if result != 1 { return result }
                break
            }
            RunLoop.current.run(until:Date(timeIntervalSinceNow:0.02))
        }
    }
    // If Core Audio cannot create a private route, retain direct BlackHole
    // support for apps which do not silence the default output.
    return stream(target, target)
}

func stream(_ route: AudioDeviceID, _ target: AudioDeviceID) -> Int32 {
    var id = route
    let hz = rate(id)
    var component = AudioComponentDescription(componentType:kAudioUnitType_Output,
        componentSubType:kAudioUnitSubType_HALOutput, componentManufacturer:kAudioUnitManufacturer_Apple,
        componentFlags:0, componentFlagsMask:0)
    var unit: AudioUnit?
    guard (8000...768000).contains(hz), let item = AudioComponentFindNext(nil, &component),
          AudioComponentInstanceNew(item, &unit) == noErr, let output = unit else {return 1}
    let voice = Voice(hz)
    defer {
        AudioComponentInstanceDispose(output)
        withExtendedLifetime(voice) {}
    }
    let global = kAudioUnitScope_Global, input = kAudioUnitScope_Input
    let device = kAudioOutputUnitProperty_CurrentDevice
    let size = UInt32(MemoryLayout<AudioDeviceID>.size)
    func valid() -> Bool {
        var active = AudioDeviceID(kAudioObjectUnknown), n = size
        return AudioUnitGetProperty(output, device, global, 0, &active, &n) == noErr
            && active == id && blackHole() == target && rate(id) == hz
            && (id == target || routedOnlyToBlackHole(id, target))
    }
    var fmt = AudioStreamBasicDescription(mSampleRate:hz, mFormatID:kAudioFormatLinearPCM,
        mFormatFlags:kAudioFormatFlagsNativeFloatPacked, mBytesPerPacket:8, mFramesPerPacket:1,
        mBytesPerFrame:8, mChannelsPerFrame:2, mBitsPerChannel:32, mReserved:0)
    var cb = AURenderCallbackStruct(inputProc:{ ctx, _, _, _, frames, io in
        guard let io, io.pointee.mNumberBuffers == 1, let ptr = io.pointee.mBuffers.mData,
              io.pointee.mBuffers.mNumberChannels == 2,
              io.pointee.mBuffers.mDataByteSize >= frames * 8 else { return kAudio_ParamError }
        Unmanaged<Voice>.fromOpaque(ctx).takeUnretainedValue().render(
            ptr.assumingMemoryBound(to:Float.self), Int(frames))
        return noErr
    }, inputProcRefCon:Unmanaged.passUnretained(voice).toOpaque())
    guard AudioUnitSetProperty(output, device, global, 0, &id, size) == noErr, valid(),
          AudioUnitSetProperty(output, kAudioUnitProperty_StreamFormat, input, 0,
            &fmt, UInt32(MemoryLayout<AudioStreamBasicDescription>.size)) == noErr,
          AudioUnitSetProperty(output, kAudioUnitProperty_SetRenderCallback, input, 0,
            &cb, UInt32(MemoryLayout<AURenderCallbackStruct>.size)) == noErr,
          AudioUnitInitialize(output) == noErr else {return 1}
    defer { AudioUnitUninitialize(output) }
    guard AudioOutputUnitStart(output) == noErr else {return 1}
    defer { AudioOutputUnitStop(output) }
    guard valid() else {return 1}
    let hold = holdVoiceLevel(target)
    defer { _ = hold?(target, 1.0, nil, 0) }
    print(hold != nil ? "GUARDED" : (id == target ? "READY" : "ISOLATED"))
    fflush(stdout)
    return receive(valid, voice) ? 0 : 3
}

let status = run()
if status == 1 {print("ERROR")}
exit(status)
