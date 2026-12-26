import SwiftUI
import AppKit

let blue=Color(red:0.13,green:0.35,blue:0.92)
let ink=Color(red:0.07,green:0.12,blue:0.27)
struct MiniDrawing: View {
    var body:some View {
        ZStack {
            Ellipse().fill(ink.opacity(0.38)).frame(width:138,height:20).blur(radius:10).offset(y:37)
            RoundedRectangle(cornerRadius:20).fill(Color(white:0.16)).frame(width:122,height:22).offset(y:33)
            RoundedRectangle(cornerRadius:23,style:.continuous)
                .fill(LinearGradient(colors:[Color(white:0.52),Color(white:0.79),Color(white:0.93),Color(white:0.73),Color(white:0.5)],startPoint:.leading,endPoint:.trailing))
                .frame(width:150,height:81).offset(y:2)
            RoundedRectangle(cornerRadius:24,style:.continuous)
                .fill(LinearGradient(colors:[Color.white,Color(white:0.8),Color(white:0.94)],startPoint:.topLeading,endPoint:.bottomTrailing))
                .overlay(RoundedRectangle(cornerRadius:24,style:.continuous).stroke(.white.opacity(0.7),lineWidth:0.8))
                .frame(width:150,height:59).offset(y:-10)
            Image(systemName:"apple.logo").resizable().aspectRatio(contentMode:.fit).frame(width:30,height:30)
                .foregroundStyle(.black.opacity(0.78)).scaleEffect(x:1,y:0.59).offset(y:-10)
            HStack(spacing:7) {
                ForEach(0..<2,id:\.self){_ in
                    Capsule().fill(Color.black.opacity(0.84)).frame(width:10,height:3)
                }
                Spacer()
                Circle().fill(.white).frame(width:3).shadow(color:.white,radius:2)
                Circle().fill(Color(white:0.15)).frame(width:5)
            }.frame(width:98).offset(y:30)
        }.rotationEffect(.degrees(-7)).frame(width:158,height:124)
    }
}
struct DetailRow:View {
    var icon:String
    var name:String
    var value:String
    var body:some View {
        HStack(spacing:11) {
            Image(systemName:icon).font(.system(size:14,weight:.medium)).foregroundStyle(blue).frame(width:20)
            Text(name).font(.system(size:13,weight:.medium))
            Spacer()
            Text(value).font(.system(size:13)).foregroundStyle(.secondary).monospacedDigit()
        }.padding(.horizontal,15).frame(height:40)
    }
}
struct Home:View {
    @ObservedObject var model:Client
    var live:Bool {model.phase == .active}
    var working:Bool {model.phase == .starting || model.phase == .stopping}
    var body:some View {
        VStack(spacing:0){
            ZStack(alignment:.leading) {
                RoundedRectangle(cornerRadius:19,style:.continuous)
                    .fill(LinearGradient(colors:[Color(red:0.087,green:0.16,blue:0.38),Color(red:0.16,green:0.32,blue:0.8),Color(red:0.34,green:0.62,blue:0.97)],startPoint:.topLeading,endPoint:.bottomTrailing))
                ForEach(0..<4,id:\.self){ i in
                    Circle().stroke(.white.opacity(0.11),lineWidth:1)
                        .frame(width:CGFloat(174+65*i),height:CGFloat(174+65*i))
                        .position(x:343,y:76)
                }
                HStack(spacing:0) {
                    VStack(alignment:.leading,spacing:0){
                        HStack(spacing:7) {
                            Circle().fill(live ? Color.mint : (working ? Color.yellow : Color.white.opacity(0.72))).frame(width:7,height:7)
                            Text(live ? "已连接" : (working ? "连接处理中" : "远程桌面")).font(.system(size:12,weight:.medium))
                        }.foregroundStyle(.white.opacity(0.92))
                        Text("Mac mini").font(.system(size:32,weight:.bold)).tracking(-0.9).foregroundStyle(.white).padding(.top,9)
                        Text(model.host.isEmpty ? "在下方输入连接信息" : model.host).font(.system(size:13,design:.monospaced)).foregroundStyle(.white.opacity(0.8)).padding(.top,5)
                    }
                    Spacer()
                    MiniDrawing().accessibilityHidden(true)
                }.padding(.horizontal,24)
            }.frame(height:143).clipShape(RoundedRectangle(cornerRadius:19,style:.continuous))
            VStack(spacing:0){
                DetailRow(icon:"display",name:"共享画面",value:model.size+"   ·   "+(live ? (model.hw ? "HEVC 硬解" : "HEVC") : "HEVC"))
                Divider().padding(.leading,46)
                HStack(spacing:11) {
                    Image(systemName:"film.stack").font(.system(size:14,weight:.medium)).foregroundStyle(blue).frame(width:20)
                    Text("帧率上限").font(.system(size:13,weight:.medium))
                    Spacer()
                    if live {
                        Text(model.presentedFPS.map { String(format:"实际 %.1f FPS", $0) } ?? "实际 — FPS")
                            .font(.system(size:12)).foregroundStyle(.secondary).monospacedDigit()
                            .help("本机每秒提交显示的画面数，画面静止时会降低。")
                    }
                    Picker("帧率上限", selection: Binding(get:{ model.frameLimit }, set:model.setFrameLimit)) {
                        ForEach(frameLimits,id:\.self) { fps in Text("\(fps) FPS").tag(fps) }
                    }
                    .labelsHidden().pickerStyle(.menu).controlSize(.small).frame(width:88)
                }.padding(.horizontal,15).frame(height:40)
                Divider().padding(.leading,46)
                DetailRow(icon:"gauge.with.dots.needle.67percent",name:"目标码率",value:live && model.rate>0 ? String(format:"%.1f Mbps", Double(model.rate)/1000) : "18 – 65 Mbps")
                Divider().padding(.leading,46)
                DetailRow(icon:"point.3.connected.trianglepath.dotted",name:"传输方式",value:live ? (model.assist ? "SSH 双路启动" : (model.reliable ? (model.burst ? "SSH 画面与操作分离" : "SSH 可靠传输") : "直连")) : (model.reliable ? (model.burst ? "SSH 双路传输" : "SSH 可靠传输") : "直连"))
                Divider().padding(.leading,46)
                DetailRow(icon:live ? "square.stack.3d.up":"rectangle.and.hand.point.up.left",name:live ? "视频队列":"触控板速度",value:live ? "\(model.backlog) 个包":"\(model.speed)%")
            }.background(Color(nsColor:.controlBackgroundColor),in:RoundedRectangle(cornerRadius:14,style:.continuous))
             .overlay(RoundedRectangle(cornerRadius:14,style:.continuous).stroke(.primary.opacity(0.08))).padding(.top,16)
            Spacer(minLength:10)
            Group{
                if working {
                    HStack(spacing:8){ProgressView().controlSize(.small);Text(model.progress)}
                } else if !model.alertText.isEmpty {
                    Text(model.alertText).foregroundStyle(.orange)
                } else if live {
                    if prefs.bool(forKey:"keys") && !model.trust && model.keyboardStatus != "active" {
                        Button("启用系统快捷键转发需允许辅助功能…",action:model.requestAccess).buttonStyle(.link)
                    } else {
                        Text(model.syncOn ? "剪贴板和输入法服务已连接" : (model.syncFailed ? "同步服务离线，画面仍可用" : "画面已连接，正在检查同步服务"))
                    }
                } else {
                    HStack(spacing:8) {
                        TextField("远端主机名或 IPv4",text:$model.host)
                        TextField("macOS 短用户名",text:$model.account)
                    }.textFieldStyle(.roundedBorder)
                }
            }.font(.system(size:12)).foregroundStyle(.secondary).lineLimit(2).multilineTextAlignment(.center).frame(height:34)
            HStack(spacing:10){
                if live {
                    Button("断开连接",role:.destructive,action:model.disconnect).controlSize(.large)
                }
                Button {
                    if live {model.focus()} else if working {model.disconnect()} else {model.connect()}
                } label:{
                    HStack(spacing:8){
                        Image(systemName:working ? "xmark" : (live ? "arrow.up.forward.square" : "rectangle.connected.to.line.below"))
                        Text(working ? (model.phase == .stopping ? "正在断开" : "取消连接") : (live ? "返回共享画面":"连接 Mac mini"))
                    }.font(.system(size:15,weight:.semibold)).foregroundStyle(.white)
                    .frame(maxWidth:.infinity,minHeight:43)
                    .background(LinearGradient(colors:[blue,Color(red:0.20,green:0.43,blue:0.98)],startPoint:.topLeading,endPoint:.bottomTrailing),in:RoundedRectangle(cornerRadius:11))
                    .contentShape(Rectangle())
                }.buttonStyle(.plain).disabled(model.phase == .stopping).keyboardShortcut(.defaultAction)
            }.padding(.top,7)
        }
        .alert("无法保存帧率上限", isPresented: $model.frameLimitSaveFailed) {
            Button("好", role: .cancel) {}
        } message: {
            Text("已保留原设置。请检查本机应用支持目录的写入权限。")
        }
    }
}
struct Panel:View {
    @ObservedObject var model:Client
    @AppStorage("clip") private var clip=true
    @AppStorage("ime") private var ime=true
    @AppStorage("keys") private var keys=true
    @AppStorage("smooth") private var smooth=true
    @AppStorage("quick") private var quick=true
    var body:some View {
        VStack(spacing:0) {
            HStack {
                Button{model.persist();model.page=false} label:{Label("返回",systemImage:"chevron.left")}
                Spacer()
                Text("连接设置").font(.headline)
                Spacer()
                Button("完成"){model.persist();model.page=false}.keyboardShortcut(.defaultAction)
            }.padding(.bottom,10)
            Form {
                Section {
                    Toggle("SSH 可靠传输",isOn:$model.reliable)
                    Toggle("双路启动并分开传输画面与操作",isOn:$model.burst).disabled(!model.reliable)
                }
                Section {
                    Picker("触控板滚动速度",selection:$model.speed) {
                        ForEach(speeds,id:\.self){ n in Text("\(n)%").tag(n) }
                    }
                    Toggle("平滑触控板滚动",isOn:$smooth)
                    Toggle("起滑和反向立即响应",isOn:$quick).disabled(!smooth)
                }
                Section {
                    Toggle("共享剪贴板",isOn:$clip)
                    Toggle("同步中英文输入法",isOn:$ime)
                    Toggle("将键盘快捷键发给 Mac mini",isOn:$keys)

                }
            }.toggleStyle(.switch).controlSize(.small).formStyle(.grouped).scrollContentBackground(.hidden)
            if keys && !model.trust {
                Button("为快捷键开启辅助功能权限…",action:model.requestAccess).buttonStyle(.link)
            } else {
                Text("设置用于下次连接。多指横滑切换桌面始终保留在本机。").font(.caption).foregroundStyle(.secondary)
            }
        }
    }
}
struct Root:View {
    static let contentSize = CGSize(width:478, height:492)
    @ObservedObject var model:Client
    var body:some View {
        VStack(spacing:0) {
            if model.page { Panel(model:model) }
            else {
                Home(model:model)
            }
        }
        .padding(.horizontal,22).padding(.top,10).padding(.bottom,20)
        .frame(width:Self.contentSize.width, height:Self.contentSize.height)
        .background(Color(nsColor:.windowBackgroundColor))
    }
}
