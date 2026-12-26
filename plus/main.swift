import AppKit
import SwiftUI

let app=NSApplication.shared
class Delegate:NSObject, NSApplicationDelegate,NSWindowDelegate {
    let client=Client()
    var window:NSWindow!
    var gear:NSButton!
    var wantsQuit=false
    var hosting:NSHostingView<Root>!
    func applicationDidFinishLaunching(_ notification:Notification){
        let menu=NSMenu()
        let top=NSMenuItem()
        let file=NSMenu()
        file.addItem(withTitle:"关于 iShareScreen Plus",action:#selector(NSApplication.orderFrontStandardAboutPanel(_:)),keyEquivalent:"")
        file.addItem(.separator())
        file.addItem(withTitle:"连接设置…",action:#selector(settings),keyEquivalent:",").target=self
        file.addItem(withTitle:"使用说明",action:#selector(help),keyEquivalent:"?").target=self
        file.addItem(.separator())
        file.addItem(withTitle:"隐藏 iShareScreen Plus",action:#selector(NSApplication.hide(_:)),keyEquivalent:"h")
        file.addItem(withTitle:"退出 iShareScreen Plus",action:#selector(NSApplication.terminate(_:)),keyEquivalent:"q")
        top.submenu=file;menu.addItem(top)
        let windowItem=NSMenuItem()
        let wm=NSMenu(title:"窗口");windowItem.submenu=wm;menu.addItem(windowItem)
        wm.addItem(withTitle:"连接面板",action:#selector(openPanel),keyEquivalent:"1").target=self
        wm.addItem(withTitle:"最小化",action:#selector(NSWindow.performMiniaturize(_:)),keyEquivalent:"m")
        wm.addItem(withTitle:"关闭",action:#selector(NSWindow.performClose(_:)),keyEquivalent:"w")
        app.mainMenu=menu
        window=NSWindow(contentRect:NSRect(origin:.zero,size:Root.contentSize),styleMask:[.titled,.closable,.miniaturizable],backing:.buffered,defer:false)
        window.title="iShareScreen Plus"
        window.titlebarAppearsTransparent=true
        window.delegate=self
        window.isReleasedWhenClosed=false
        let right=NSTitlebarAccessoryViewController()
        let box=NSView(frame:NSRect(x:0,y:0,width:54,height:30))
        gear=NSButton(image:NSImage(systemSymbolName:"gearshape",accessibilityDescription:"连接设置")!,target:self,action:#selector(settings))
        gear.frame=NSRect(x:4,y:1,width:32,height:27)
        gear.isBordered=false
        gear.toolTip="连接设置"
        box.addSubview(gear)
        right.view=box;right.layoutAttribute = .right
        window.addTitlebarAccessoryViewController(right)
        hosting=NSHostingView(rootView:Root(model:client))
        window.contentView=hosting
        window.center()
        // The remote view owns the Dock tile and the Mac mini menu while connected.
        // Keep the controller alive as a panel, without a menu-bar status item.
        client.willStart={ [weak self] in
            guard let self else{return}
            self.gear.isEnabled=false
            self.window.styleMask.remove(.miniaturizable)
            self.window.collectionBehavior = [.moveToActiveSpace,.fullScreenAuxiliary]
            app.setActivationPolicy(.accessory)
            self.window.makeKeyAndOrderFront(nil)
        }
        client.showPanel={ [weak self] in self?.openPanel() }
        client.hidePanel={ [weak self] in self?.window.orderOut(nil) }
        client.didConnect={ [weak self] in self?.client.focus() }
        client.didFinish={ [weak self] in
            guard let self else{return}
            if self.wantsQuit {app.reply(toApplicationShouldTerminate:true)}
            else {
                app.setActivationPolicy(.regular)
                self.window.styleMask.insert(.miniaturizable)
                self.window.collectionBehavior = []
                self.openPanel()
                if self.client.reconnectAfterStop {
                    self.client.reconnectAfterStop=false
                    self.client.connect()
                }
            }
        }
        #if RENDER_CHECK
        if CommandLine.arguments.contains("--render-ui") {
            DispatchQueue.main.asyncAfter(deadline:.now()+0.5){ self.render("home")
                self.client.trust=false
                self.client.page=true
                DispatchQueue.main.asyncAfter(deadline:.now()+0.55) { self.render("settings")
                    self.client.page=false
                    self.client.phase = .active
                    self.client.presentedFPS = Double(self.client.frameLimit) - 0.2
                    self.client.hw=true
                    self.client.rate=50000
                    self.client.assist=true
                    self.client.syncOn=true
                    DispatchQueue.main.asyncAfter(deadline:.now()+0.25){self.render("live");exit(0)} }
            }
            return
        }
        #endif
        openPanel()
        if CommandLine.arguments.contains("--connect"){client.connect()}
    }
    #if RENDER_CHECK
    func render(_ name:String){
        hosting.layoutSubtreeIfNeeded()
        let b=hosting.bounds
        if let rep=hosting.bitmapImageRepForCachingDisplay(in:b){
            hosting.cacheDisplay(in:b,to:rep)
            let url=URL(fileURLWithPath:fm.currentDirectoryPath).appendingPathComponent(name+".png")
            try? rep.representation(using:.png,properties:[:])?.write(to:url)
        }
    }
    #endif
    @objc func openPanel(){
        guard let window else{return}
        client.refreshFrameLimit()
        client.trust=AXIsProcessTrusted()
        gear.isEnabled = client.phase == .idle
        window.makeKeyAndOrderFront(nil)
        app.activate(ignoringOtherApps:true)
    }
    @objc func settings(){
        if client.phase == .idle {
            if client.page {client.persist()}
            client.page.toggle()
        }
        openPanel()
    }
    @objc func help(){
        if let u=Bundle.main.url(forResource:"使用说明",withExtension:"txt"){NSWorkspace.shared.open(u)}
    }
    func applicationDidBecomeActive(_ notification:Notification){
        client.trust=AXIsProcessTrusted()
        gear?.isEnabled=client.phase == .idle
    }
    func applicationShouldHandleReopen(_ sender:NSApplication,hasVisibleWindows flag:Bool)->Bool{
        if client.phase == .active {client.focus()} else {openPanel()}
        return true
    }
    func windowShouldClose(_ sender:NSWindow)->Bool{
        if client.phase == .idle {app.terminate(nil)}
        else if client.phase == .active {client.focus()}
        else if client.phase == .starting {client.disconnect()}
        return false
    }
    func applicationShouldTerminate(_ sender:NSApplication)->NSApplication.TerminateReply{
        client.reconnectAfterStop=false
        if client.page {client.persist()}
        if client.viewer?.isRunning == true {
            wantsQuit=true
            if client.phase != .stopping {client.disconnect()}
            return .terminateLater
        }
        return .terminateNow
    }
}

let delegate=Delegate()
app.delegate=delegate
#if RENDER_CHECK
app.setActivationPolicy(.accessory)
#else
app.setActivationPolicy(.regular)
#endif
app.run()
