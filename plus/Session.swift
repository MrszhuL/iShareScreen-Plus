import AppKit
import SwiftUI
import Foundation

let support = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent("Library/Application Support/iShareScreen Plus Open",isDirectory:true)
let worker = Bundle.main.bundleURL.appendingPathComponent("Contents/MacOS/ScreenSession")
let prefs = UserDefaults.standard
let speeds = [50,60,70,75,80,85,90,95,100]
let frameLimits = [15,24,30,45,60,90,120]
let fm = FileManager.default

enum Phase {case idle, starting, active, stopping}
final class Client: ObservableObject {
    @Published var phase: Phase = .idle
    @Published var page = false
    @Published var alertText = ""
    @Published var progress = ""
    @Published var speed = 80
    @Published private(set) var frameLimit = 60
    @Published var presentedFPS: Double?
    @Published var frameLimitSaveFailed = false
    private let frameLimitURL = support.appendingPathComponent("frame-limit.txt")
    @Published var reliable = true
    @Published var burst = true
    @Published var hw = false
    @Published var assist = false
    @Published var rate = 0
    @Published var size = "3584 × 2240"
    @Published var backlog = 0
    @Published var trust = AXIsProcessTrusted()
    @Published var syncOn = false
    @Published var syncFailed = false
    var viewer:Process?
    var router:ShortcutRouter?
    var canceled = false
    var reconnectAfterStop = false
    var errors = Pipe()
    var stopURL = support.appendingPathComponent("stop")
    var willStart:(()->Void)?
    var showPanel:(()->Void)?
    var hidePanel:(()->Void)?
    var didConnect:(()->Void)?
    var didFinish:(()->Void)?
    var keyboardStatus:String {
        let url=support.appendingPathComponent("shortcut-\(getpid()).keyboard")
        return (try? String(contentsOf:url,encoding:.utf8)) ?? ""
    }
    init() {
        prefs.register(defaults:["keys":true,"smooth":true,"quick":true,"clip":true,"ime":true])
        reload()
        refreshFrameLimit()
    }
    func refreshFrameLimit() {
        // The remote window can change this preference while the panel is hidden.
        let value: Int
        do {
            let raw = try String(contentsOf: frameLimitURL, encoding: .ascii)
                .trimmingCharacters(in: .whitespacesAndNewlines)
            value = frameLimits.first(where: { String($0) == raw }) ?? 60
        } catch {
            guard !fm.fileExists(atPath: frameLimitURL.path) else { return }
            value = 60
        }
        if frameLimit != value { frameLimit = value }
    }
    func setFrameLimit(_ value: Int) {
        guard frameLimits.contains(value) else { return }
        do {
            try fm.createDirectory(at: support, withIntermediateDirectories: true, attributes: [.posixPermissions:0o700])
            try Data(String(value).utf8).write(to: frameLimitURL, options: .atomic)
            frameLimit = value
        } catch {
            frameLimitSaveFailed = true
        }
    }
    func reload(){
        if fm.fileExists(atPath:support.appendingPathComponent("initialized").path) {
            reliable=fm.fileExists(atPath:support.appendingPathComponent("reliable.enabled").path)
            burst=fm.fileExists(atPath:support.appendingPathComponent("startup-assist.enabled").path)
            if let input=try? String(contentsOf:support.appendingPathComponent("vertical-percent.txt"),encoding:.utf8),
               let num=Int(input.trimmingCharacters(in:.whitespacesAndNewlines)),speeds.contains(num){ speed=num }
        }
        trust = AXIsProcessTrusted()
    }
    func save() throws {
        try fm.createDirectory(at:support,withIntermediateDirectories:true,attributes:[.posixPermissions:0o700])
        for (key,value) in [("reliable.enabled",reliable),("startup-assist.enabled",burst)] {
            let p=support.appendingPathComponent(key)
            if value {try Data().write(to:p,options:.atomic)}
            else if fm.fileExists(atPath:p.path){try fm.removeItem(at:p)}
        }
        try Data(String(speed).utf8).write(to:support.appendingPathComponent("vertical-percent.txt"),options:.atomic)
        try Data().write(to:support.appendingPathComponent("initialized"),options:.atomic)
    }
    func persist(){
        do { try save() }
        catch { alertText="无法保存连接偏好，请检查本机应用支持目录。" }
    }
    @Published var host = prefs.string(forKey:"host") ?? ""
    @Published var account = prefs.string(forKey:"account") ?? ""

    private func password() -> String? {
        let dialog = NSAlert()
        dialog.messageText = "登录远程 Mac"
        dialog.informativeText = account + " @ " + host
        dialog.addButton(withTitle:"连接")
        dialog.addButton(withTitle:"取消")
        let field = NSSecureTextField(frame:NSRect(x:0,y:0,width:280,height:24))
        field.placeholderString = "屏幕共享密码"
        dialog.accessoryView = field
        dialog.window.initialFirstResponder = field
        guard dialog.runModal() == .alertFirstButtonReturn else { return nil }
        let value = field.stringValue
        field.stringValue = ""
        return value
    }

    func connect(){
        guard phase == .idle else {return}
        host=host.trimmingCharacters(in:.whitespacesAndNewlines)
        account=account.trimmingCharacters(in:.whitespacesAndNewlines)
        guard host.range(of:#"^[A-Za-z0-9][A-Za-z0-9.-]{0,252}$"#,options:.regularExpression) != nil,
              account.range(of:#"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$"#,options:.regularExpression) != nil else {
            page=false
            alertText="请填写远程 Mac 的主机名或 IPv4 地址，以及 macOS 短用户名。"
            return
        }
        guard let secret=password(), !secret.isEmpty, secret.utf8.count <= 1024,
              !secret.contains(where:{ $0.isNewline || $0 == "\0" }) else { return }
        prefs.set(host,forKey:"host")
        prefs.set(account,forKey:"account")
        page=false
        alertText=""
        do { try save() } catch { alertText="无法建立本机配置目录。"; return }
        canceled=false
        progress="正在准备连接…"
        phase = .starting
        size="3584 × 2240"
        hw=false
        syncOn=false
        syncFailed=false
        rate=0
        presentedFPS=nil
        stopURL=support.appendingPathComponent("end-\(UUID().uuidString)")
        let v=Process(), pipe=Pipe()
        viewer=v
        v.qualityOfService = .userInitiated
        v.executableURL=worker
        v.arguments=["--session"]
        v.currentDirectoryURL=support
        var e=ProcessInfo.processInfo.environment.filter{ !$0.key.hasPrefix("PYTHON") && !$0.key.hasPrefix("ISS_") && !$0.key.hasPrefix("DYLD_") }
        e["PATH"]="/usr/bin:/bin:/usr/sbin:/sbin"
        e["ISS_PLUS_STOP"]=stopURL.path
        e["ISS_PLUS_HOST"]=host
        e["ISS_PLUS_ACCOUNT"]=account
        if CommandLine.arguments.contains("--measure"){e["ISS_MEASURE"]="1"}
        for (name,key) in [("ROUTE_KEYS","keys"),("CLIP_SYNC","clip"),("IME_SYNC","ime"),("SMOOTH","smooth"),("QUICK","quick")] {
            e["ISS_"+name]=prefs.bool(forKey:key) ? "1":"0"
        }
        v.environment=e
        let r=ShortcutRouter(v,support)
        router=r
        r.update={ [weak self] line in self?.process(line) }
        errors=Pipe()
        v.standardError=errors
        errors.fileHandleForReading.readabilityHandler = { h in
            if h.availableData.isEmpty {h.readabilityHandler=nil}
        }
        v.standardInput=pipe
        v.terminationHandler={ [weak self] process in
            DispatchQueue.main.async { [weak self] in
                guard let self=self,self.viewer === process else{return}
                self.finish(status:process.terminationStatus)
            }
        }
        do {
            willStart?()
            try v.run()
            try pipe.fileHandleForWriting.write(contentsOf:Data((secret+"\n").utf8))
            try pipe.fileHandleForWriting.close()
        } catch {
            if v.isRunning {v.terminate()}
            try? pipe.fileHandleForWriting.close()
            finish(status:72)
        }
    }
    func process(_ line:String) {
        guard phase == .starting || phase == .active else{return}
        if line=="iss-reconnect" {
            guard phase == .active else{return}
            reconnectAfterStop=true
            disconnect()
            return
        }
        if line=="iss-panel" {
            if phase == .active {showPanel?()}
            return
        }
        if line.hasPrefix("iss-stage ") {
            let stage=String(line.dropFirst(10))
            progress=["starting SSH":"正在连接 Mac mini…", "SSH established":"正在建立视频通道…","ready rfb":"正在协商屏幕共享…","connected":"正在等待首帧…"][stage] ?? progress
            return
        }
        if line.hasPrefix("iss-sync ") {syncOn=line.hasSuffix(" 1");syncFailed = !syncOn;return}
        let a=line.split(separator:" ")
        guard (7...8).contains(a.count),a[0]=="iss-live" else{return}
        let fps = a.count == 8 ? Double(a[7]) : nil
        presentedFPS = fps.flatMap { $0.isFinite && $0 >= 0 ? $0 : nil }
        refreshFrameLimit()
        hw=a[1]=="1";rate=Int(a[2]) ?? 0;assist=a[3]=="1";backlog=Int(a[4]) ?? 0
        size="\(a[5]) × \(a[6])"
        if phase == .starting {phase = .active;didConnect?()}
    }
    func focus() {
        guard let v=viewer, v.isRunning else{return}
        hidePanel?()
        if let remote=NSRunningApplication(processIdentifier:v.processIdentifier) {
            NSApp.yieldActivation(to:remote)
            remote.activate(options:[.activateAllWindows])
        }
    }
    func disconnect(){
        guard let v=viewer else{return}
        let wait=phase == .active
        phase = .stopping
        canceled=true
        progress="正在断开连接…"
        if wait {try? Data().write(to:stopURL,options:.atomic)}
        else if v.isRunning {v.interrupt()}
        DispatchQueue.main.asyncAfter(deadline:.now()+5){ [weak self] in
            if let self=self, self.viewer === v, v.isRunning {
                self.progress="正在等待传输结束…"
                if !wait || self.keyboardStatus.isEmpty {v.interrupt()}
            }
        }
    }
    func finish(status:Int32){
        let showed=phase == .active
        errors.fileHandleForReading.readabilityHandler=nil
        try? fm.removeItem(at:stopURL)
        try? fm.removeItem(at:support.appendingPathComponent("session.json"))
        router?.close()
        viewer=nil;router=nil
        phase = .idle
        progress="";size="3584 × 2240"
        if !canceled && (status != 0 || !showed) {
            if status==72 {alertText="无法启动应用组件，请重新安装完整的应用包。"}
            else {alertText="连接已中断，请检查网络、屏幕共享账号及 SSH 密钥和主机验证。"}
        }
        reload()
        didFinish?()
    }
    func requestAccess(){
        let options=["AXTrustedCheckOptionPrompt":true] as CFDictionary
        _=AXIsProcessTrustedWithOptions(options)
        if let url=URL(string:"x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"){NSWorkspace.shared.open(url)}
    }
}
