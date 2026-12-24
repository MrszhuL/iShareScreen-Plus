"""Native, main-thread full-frame presentation for the paired Mac."""
import ctypes as ct
from pathlib import Path
import time
import objc
import glfw

stats = dict(native=False, enqueued=0, flushes=0, ready=False, fail=0,
             present_slow=0, max_submit_ms=0)
lib = ct.CDLL(str(Path(__file__).with_name("libISSDisplay.dylib")))
ptr = ct.c_void_p
lib.iss_open.argtypes = [ptr]
lib.iss_open.restype = ptr
lib.iss_show.argtypes = [ptr, ptr]
lib.iss_show.restype = ct.c_int
lib.iss_close.argtypes = [ptr]
lib.iss_close.restype = None


class Display:
    def __init__(self, window):
        self.window = window
        self.handle = lib.iss_open(glfw.get_cocoa_window(window))
        if not self.handle:
            raise RuntimeError("Native view unavailable")
        stats.update(native=True, ready=False)
        self.pending_since = None

    def show(self, tile):
        try:
            start = time.monotonic()
            result = lib.iss_show(self.handle, objc.pyobjc_id(tile.owner.buf))
            if result < 0:
                stats["fail"] = result
                return False
            elapsed = (time.monotonic() - start) * 1000
            stats["present_slow"] += int(elapsed > 8.33)
            stats["max_submit_ms"] = max(stats["max_submit_ms"], round(elapsed, 2))
            stats["enqueued"] += 1
            stats["ready"] = bool(result & 1)
            stats["flushes"] += int(bool(result & 2))
            if stats["ready"] or not glfw.get_window_attrib(self.window, glfw.VISIBLE):
                self.pending_since = None
            elif self.pending_since is None:
                self.pending_since = start
            elif start - self.pending_since > 2 and glfw.get_window_attrib(self.window, glfw.FOCUSED):
                stats["fail"] = -7
                return False
            stats["surface"] = glfw.get_framebuffer_size(self.window)
            return True
        except Exception:
            stats["fail"] = -8
            return False

    def close(self):
        if self.handle:
            lib.iss_close(self.handle)
            self.handle = None
            stats["native"] = False
