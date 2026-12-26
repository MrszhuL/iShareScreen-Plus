import Carbon
import AppKit
final class ShortcutRouter {
    var update: ((String)->Void)?
    private let child: Process
    private var tapped: CFMachPort?
    private var source: CFRunLoopSource?
    private var enabled = false
    private var allowSwitch = false
    private var armed = false
    private var lastStatus = ""
    private var timer: Timer?
    private var swallowed: Set<Int64> = []
    private var buffer = Data()
    private let statusURL: URL
    private let input = Pipe()

    init(_ child: Process, _ directory: URL) {
        self.child = child
        statusURL = directory.appendingPathComponent("shortcut-\(getpid()).status")
        child.environment?["ISS_SHORTCUT_STATUS"] = statusURL.path
        child.standardOutput = input
        input.fileHandleForReading.readabilityHandler = { [weak self] handle in
            let chunk = handle.availableData
            if chunk.isEmpty {handle.readabilityHandler=nil;return}
            DispatchQueue.main.async {self?.receive(chunk)}
        }
        timer = Timer.scheduledTimer(withTimeInterval:0.35,repeats:true){ [weak self] _ in self?.refresh() }
    }

    private func receive(_ data:Data) {
        buffer.append(data)
        while let index=buffer.firstIndex(of:10) {
            let text=String(decoding:buffer[..<index],as:UTF8.self)
            buffer.removeSubrange(...index)
            if text=="iss-panel" || text=="iss-reconnect" || text.hasPrefix("iss-live ") || text.hasPrefix("iss-sync ") || text.hasPrefix("iss-stage ") {update?(text); continue}
            switch text {
            case "iss-shortcut ready": armed=true
            case "iss-shortcut off": enabled=false
            case "iss-shortcut space": enabled=true;allowSwitch=false
            case "iss-shortcut both": enabled=true;allowSwitch=true
            case "iss-shortcut grant":
                if !AXIsProcessTrusted() {
                    let options=["AXTrustedCheckOptionPrompt":true] as CFDictionary
                    _ = AXIsProcessTrustedWithOptions(options)
                }
            default: continue
            }
            refresh()
        }
        if buffer.count>8192 {buffer.removeAll()}
    }

    private var focused: Bool {
        armed && enabled && child.isRunning && NSWorkspace.shared.frontmostApplication?.processIdentifier == child.processIdentifier
    }
    private func status(_ text:String){
        if text == lastStatus {return}
        lastStatus=text
        try? Data(text.utf8).write(to:statusURL,options:.atomic)
    }
    private func detach(){
        if let p=tapped { CGEvent.tapEnable(tap:p,enable:false) }
        if let s=source { CFRunLoopRemoveSource(CFRunLoopGetMain(),s,.commonModes) }
        if let p=tapped { CFMachPortInvalidate(p) }
        source=nil;tapped=nil;swallowed.removeAll()
    }
    func close(){
        timer?.invalidate()
        armed=false
        update=nil
        input.fileHandleForReading.readabilityHandler=nil
        try? FileManager.default.removeItem(at:statusURL.deletingPathExtension().appendingPathExtension("keyboard"))
        detach()
        try? FileManager.default.removeItem(at:statusURL)
    }
    private func refresh(){
        guard armed else{return}
        guard AXIsProcessTrusted() else { if tapped != nil {detach()};status("permission");return }
        guard focused else { if tapped != nil {detach()};status("idle");return }
        if tapped != nil{return}
        let mask=(CGEventMask(1)<<CGEventType.keyDown.rawValue) | (CGEventMask(1)<<CGEventType.keyUp.rawValue)
        let callback:CGEventTapCallBack = { _,type,event,ptr in
            guard let ptr=ptr else{return Unmanaged.passUnretained(event)}
            let router=Unmanaged<ShortcutRouter>.fromOpaque(ptr).takeUnretainedValue()
            if type == .tapDisabledByTimeout || type == .tapDisabledByUserInput {
                if let tap=router.tapped,router.focused {CGEvent.tapEnable(tap:tap,enable:true)}
                return Unmanaged.passUnretained(event)
            }
            let code=event.getIntegerValueField(.keyboardEventKeycode)
            guard code==49 || (code==48 && router.allowSwitch) else {return Unmanaged.passUnretained(event)}
            if type == .keyUp {
                return router.swallowed.remove(code) == nil ? Unmanaged.passUnretained(event) : nil
            }
            guard type == .keyDown, event.flags.intersection([.maskCommand,.maskShift,.maskAlternate,.maskControl]) == .maskCommand,router.focused,!IsSecureEventInputEnabled() else {return Unmanaged.passUnretained(event)}
            if event.getIntegerValueField(.keyboardEventAutorepeat)==0 {
                if kill(router.child.processIdentifier,code==49 ? SIGUSR1:SIGUSR2) != 0 {return Unmanaged.passUnretained(event)}
                router.swallowed.insert(code)
            }
            return nil
        }
        guard let tap=CGEvent.tapCreate(tap:.cgSessionEventTap,place:.headInsertEventTap,options:.defaultTap,eventsOfInterest:mask,callback:callback,userInfo:Unmanaged.passUnretained(self).toOpaque()),
              let src=CFMachPortCreateRunLoopSource(kCFAllocatorDefault,tap,0) else {
            status("failed");return
        }
        tapped=tap;source=src
        CFRunLoopAddSource(CFRunLoopGetMain(),src,.commonModes)
        CGEvent.tapEnable(tap:tap,enable:true)
        status("active")
    }
}
