import AppKit
func color(_ c:Int,_ alpha:CGFloat=1)->NSColor {
    NSColor(srgbRed:CGFloat(c >> 16)/255,green:CGFloat((c >> 8) & 255)/255,blue:CGFloat(c & 255)/255,alpha:alpha)
}
func box(_ x:CGFloat,_ y:CGFloat,_ w:CGFloat,_ h:CGFloat,_ r:CGFloat)->NSBezierPath{
    NSBezierPath(roundedRect:NSRect(x:x,y:y,width:w,height:h),xRadius:r,yRadius:r)
}
func grad(_ shape:NSBezierPath,_ colors:[NSColor],_ angle:CGFloat=68){
    NSGradient(colors:colors)!.draw(in:shape,angle:angle)
}
func shadow(_ blur:CGFloat, _ offset:CGFloat, _ c:NSColor) {
    let s=NSShadow()
    s.shadowBlurRadius=blur
    s.shadowColor=c
    s.shadowOffset=NSSize(width:0,height:-offset)
    s.set()
}
func roundedSquare()->NSBezierPath {
    let p=NSBezierPath()
    p.move(to:.init(x:102,y:512))
    p.curve(to:.init(x:512,y:922),controlPoint1:.init(x:102,y:909),controlPoint2:.init(x:115,y:922))
    p.curve(to:.init(x:922,y:512),controlPoint1:.init(x:909,y:922),controlPoint2:.init(x:922,y:909))
    p.curve(to:.init(x:512,y:102),controlPoint1:.init(x:922,y:115),controlPoint2:.init(x:909,y:102))
    p.curve(to:.init(x:102,y:512),controlPoint1:.init(x:115,y:102),controlPoint2:.init(x:102,y:115))
    p.close()
    return p
}
func draw(_ n:Int) {
    let scale=CGFloat(n)/1024
    let bg=roundedSquare()
    NSGraphicsContext.saveGraphicsState()
    shadow(23*scale,13*scale,color(0x101331,0.32));color(0x336bff).setFill();bg.fill()
    NSGraphicsContext.restoreGraphicsState()
    grad(bg,[color(0x1623a1),color(0x255df2),color(0x45bbff)],66)
    NSGraphicsContext.saveGraphicsState()
    bg.addClip()
    for i in 0...3 {
        let sz=CGFloat(i*136+510)
        let circle=NSBezierPath(ovalIn:NSRect(x:705-sz/2,y:620-sz/2,width:sz,height:sz))
        color(0xffffff,0.12).setStroke();circle.lineWidth=6;circle.stroke()
    }
    color(0xffffff,0.28).setStroke();bg.lineWidth=9;bg.stroke()
    NSGraphicsContext.restoreGraphicsState()
    NSGraphicsContext.saveGraphicsState()
    shadow(26*scale,17*scale,color(0x021551,0.45))
    let monitor=box(202,343,620,428,68)
    color(0xdfeaff).setFill()
    box(443,266,138,125,14).fill()
    box(355,245,314,40,20).fill()
    monitor.fill()
    NSGraphicsContext.restoreGraphicsState()
    grad(box(443,265,138,88,8),[color(0xf6fbff),color(0x7c9edf)],90)
    grad(box(355,245,314,40,20),[color(0xb7d3fc),color(0xffffff)],90)
    grad(monitor,[color(0xbddcff),color(0xffffff)],76)
    let screen=box(244,390,536,339,33)
    grad(screen,[color(0x1b319d),color(0x2453cf),color(0x3a9afd)],55)
    let pointer=NSBezierPath()
    pointer.move(to:.init(x:370,y:660))
    for (x,y) in [(607,583),(514,544),(579,478),(536,436),(471,503),(431,412)]{
        pointer.line(to:.init(x:x,y:y))
    }
    pointer.close()
    pointer.lineJoinStyle = .round
    pointer.lineWidth=10
    NSGraphicsContext.saveGraphicsState()
    shadow(15*scale,8*scale,color(0x081956,0.4))
    NSColor.white.setFill();pointer.fill()
    NSGraphicsContext.restoreGraphicsState()
    NSColor.white.setStroke();pointer.stroke()
    let badge=NSBezierPath(ovalIn:.init(x:592,y:207,width:264,height:264))
    NSGraphicsContext.saveGraphicsState()
    shadow(22*scale,11*scale,color(0x051a5e,0.42))
    color(0x19cbba).setFill();badge.fill()
    NSGraphicsContext.restoreGraphicsState()
    grad(badge,[color(0x00a8ad),color(0x19e7bf)],63)
    color(0xffffff,0.82).setStroke();badge.lineWidth=10;badge.stroke()
    NSColor.white.setFill()
    box(648,317,152,44,22).fill()
    box(702,263,44,152,22).fill()
}
try FileManager.default.createDirectory(atPath:"build/AppIcon.iconset",withIntermediateDirectories:true)
for size in [16,32,128,256,512] {
  for mult in 1...2 {
    let n=size*mult
    let rep=NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:n,pixelsHigh:n,bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
    NSGraphicsContext.saveGraphicsState()
    NSGraphicsContext.current=NSGraphicsContext(bitmapImageRep:rep)
    let t=NSAffineTransform();t.scale(by:CGFloat(n)/1024);t.concat()
    draw(n)
    NSGraphicsContext.restoreGraphicsState()
    let path="build/AppIcon.iconset/icon_\(size)x\(size)"+(mult==2 ? "@2x":"")+".png"
    try rep.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:path))
  }
}
