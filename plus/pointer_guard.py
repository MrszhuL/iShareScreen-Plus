"""Keep paired remote pointer activity inside its actual foreground content view."""
import time
import glfw

# Only aggregate counters for the optional, short-lived on-device measurement.
stats = {"moves": 0, "leaves": 0, "outside": 0, "inside": False, "ignored_toolbar_moves": 0}


def _windowless_move():
    """Check the AppKit event currently being dispatched by GLFW on the main thread."""
    import AppKit
    e = AppKit.NSApplication.sharedApplication().currentEvent()
    return (e is not None and e.type() == AppKit.NSEventTypeMouseMoved
            and e.windowNumber() == 0 and e.window() is None)


class PointerBoundary:
    def __init__(self, win, leave, api=glfw):
        self.win, self.leave, self.api = win, leave, api
        self.inside = False
        self.check_after = 0.

    def exit(self):
        if self.inside:
            self.inside = stats["inside"] = False
            stats["leaves"] += 1
            self.leave()

    def _hit(self, event=None):
        # GLFW positions and content extents are both in window points.
        # Test both the queued event and the current physical location. A
        # captured drag or old momentum event can still name the remote view.
        g,win = self.api,self.win
        if not g.get_window_attrib(win,g.FOCUSED):
            return None
        width,height=g.get_window_size(win)
        if event is not None and not (0 <= event[0] < width and 0 <= event[1] < height):
            return None
        px,py=g.get_cursor_pos(win)
        if not (0 <= px < width and 0 <= py < height):
            return None
        if not g.get_window_attrib(win,g.HOVERED):
            return None
        return px, py, height

    def accept(self, event=None):
        hit = self._hit(event)
        if hit is None:
            stats["outside"] += 1
            self.exit()
            return None
        px, py, height = hit
        # A full-screen titlebar click can inject a windowless mouseMoved
        # in toolbar coordinates. GLFW subtracts its y from the content
        # height. With a fast tap this arrives *after* mouseUp, so check
        # the event itself regardless of button state. Keep the current
        # click, its release and the boundary state intact.
        # Real mouseDragged events, even very fast ones, keep their path.
        if (event is not None and event[1] - py > height / 2
                and _windowless_move()):
            stats["ignored_toolbar_moves"] += 1
            return None
        self.inside = stats["inside"] = True
        return (px, py) if event is None else event

    def check(self):
        # A Space change, overlay or focus transition can omit mouseExited.
        if not self.inside:
            return
        now=time.monotonic()
        if now >= self.check_after:
            self.check_after = now + 1/60
            if self._hit() is None:
                self.exit()
