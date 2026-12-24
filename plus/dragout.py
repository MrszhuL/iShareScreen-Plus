"""Offer completed downloads to Finder as real file URLs, copy only."""

from pathlib import Path

import AppKit as A
import objc


class DragSource(A.NSObject, protocols=[objc.protocolNamed("NSDraggingSource")]):
    def draggingSession_sourceOperationMaskForDraggingContext_(self, session, ctx):
        return (
            A.NSDragOperationCopy
            if ctx == A.NSDraggingContextOutsideApplication
            else A.NSDragOperationNone
        )

    def draggingSession_endedAtPoint_operation_(self, session, point, op):
        if op and self.panel is not None:
            self.panel.orderOut_(None)

    @objc.python_method
    def prepare(self, owner):
        self.panel = None
        self.owner = owner
        return self

    @objc.python_method
    def file_urls(self):
        return [
            A.NSURL.fileURLWithPath_(str(f)) for f in self.files if Path(f).exists()
        ]

    @objc.python_method
    def show(self, files, parent, visible=True):
        self.dismiss()
        self.files = list(files)
        if not files or parent is None:
            self.owner.message("已取回文件 · 请打开本机接收文件夹")
            return
        frame = parent.frame()
        w, h = 380, 112
        rect = A.NSMakeRect(
            frame.origin.x + (frame.size.width - w) / 2,
            frame.origin.y + (frame.size.height - h) / 2,
            w,
            h,
        )
        panel = A.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
            rect,
            A.NSWindowStyleMaskTitled
            | A.NSWindowStyleMaskClosable
            | A.NSWindowStyleMaskNonactivatingPanel,
            A.NSBackingStoreBuffered,
            False,
        )
        panel.setReleasedWhenClosed_(False)
        panel.setTitle_("从 Mac mini 拖出文件")
        panel.setCollectionBehavior_(A.NSWindowCollectionBehaviorFullScreenAuxiliary)
        panel.setHidesOnDeactivate_(False)
        view = DragArea.alloc().initWithFrame_(A.NSMakeRect(0, 0, w, h))
        view.delegate = self

        for y, size, txt in [
            (
                63,
                16,
                Path(files[0]).name if len(files) == 1 else f"已选 {len(files)} 项",
            ),
            (24, 14, "按住这里，拖到本机访达或桌面"),
        ]:
            field = A.NSTextField.labelWithString_(txt)
            field.setAlignment_(A.NSTextAlignmentCenter)
            field.setLineBreakMode_(A.NSLineBreakByTruncatingMiddle)
            field.setFont_(A.NSFont.systemFontOfSize_(size))
            field.setFrame_(A.NSMakeRect(14, y, w - 28, 24))
            view.addSubview_(field)
        panel.setContentView_(view)
        self.panel = panel
        if visible:
            parent.addChildWindow_ordered_(panel, A.NSWindowAbove)
            panel.orderFront_(None)

    @objc.python_method
    def dismiss(self):
        if self.panel is not None:
            parent = self.panel.parentWindow()
            if parent is not None:
                parent.removeChildWindow_(self.panel)
            self.panel.orderOut_(None)
            self.panel.contentView().delegate = None
            self.panel = None


class DragArea(A.NSView):
    def hitTest_(self, point):
        return self if A.NSPointInRect(point, self.frame()) else None

    def acceptsFirstMouse_(self, event):
        return True

    def mouseDown_(self, event):
        return

    def mouseDragged_(self, event):
        if self.delegate is None:
            return
        try:
            pt = self.convertPoint_fromView_(event.locationInWindow(), None)
            items = []
            for url in self.delegate.file_urls():
                obj = url
                item = A.NSDraggingItem.alloc().initWithPasteboardWriter_(obj)
                icon = A.NSWorkspace.sharedWorkspace().iconForFile_(url.path())
                item.setDraggingFrame_contents_(
                    A.NSMakeRect(pt.x - 22, pt.y - 22, 44, 44), icon
                )
                items.append(item)
            if not items:
                return
            session = self.beginDraggingSessionWithItems_event_source_(
                items, event, self.delegate
            )
            session.setDraggingFormation_(A.NSDraggingFormationStack)
        except Exception:
            self.delegate.owner.message("拖出不可用 · 请通过菜单取回")
