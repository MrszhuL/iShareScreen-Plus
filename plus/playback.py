"""Prepare the paired Mac viewer before the host starts streaming."""

import sys
import time

stats = {}


class Prepared:
    def __init__(self, adv):
        from isharescreen.frontend.desktop.gpu import Renderer, wgpu

        start = time.monotonic()
        # Cocoa's Metal surface selects BGRA, but always verify against the
        # live canvas before reusing its pipelines.
        self.shape = (
            "bgra8unorm",
            int(adv.width * adv.hidpi_scale),
            int(adv.height * adv.hidpi_scale),
        )
        self.adapter = wgpu.gpu.request_adapter_sync(
            power_preference="high-performance"
        )
        self.device = self.adapter.request_device_sync()
        self.renderer = Renderer(self.device, *self.shape)
        self.renderer._ensure_biplanar()
        # Exercise the first Metal command encoder and texture upload before
        # the host's high-rate opening burst. No screen data is involved.
        from types import SimpleNamespace
        import glfw

        glfw.init()
        import av  # noqa: F401
        target = self.device.create_texture(
            size=(16, 16, 1),
            format=self.shape[0],
            usage=wgpu.TextureUsage.RENDER_ATTACHMENT,
        )
        r = self.renderer
        try:
            r.upload_tile(
                0,
                SimpleNamespace(
                    width=16,
                    height=16,
                    chroma_width=8,
                    chroma_height=8,
                    y_stride=16,
                    uv_stride=16,
                    is_nv12_passthrough=True,
                    y=bytes(256),
                    u=bytes([128]) * 128,
                    v=None,
                ),
                16,
            )
            r.draw(target.create_view(), 16, 16)
        finally:
            target.destroy()
            r._mode = None
            r._chroma_ratio = (1.0, 1.0)
            r._content_w = r._content_h = 0
            r._dbg_tiles.clear()
        stats["prepare_ms"] = round((time.monotonic() - start) * 1000)

    def prepare_window(self, title, adv):
        """Create the actual Cocoa surface before live traffic starts."""
        import os
        import glfw
        from rendercanvas.glfw import RenderCanvas
        import native_display

        # RenderCanvas normally shows its initially hidden GLFW window on the
        # last line of its constructor. Defer that one call on this viewer's
        # main thread, restoring GLFW before any session threads are started.
        start = time.monotonic()
        show = glfw.show_window
        try:
            glfw.show_window = lambda _w: None
            win = RenderCanvas(title=title, size=(adv.width, adv.height),
                               max_fps=120, vsync=os.getenv("ISS_VSYNC", "0") != "0")
        finally:
            glfw.show_window = show
        try:
            ctx = win.get_context("wgpu")
            self.window_format = ctx.get_preferred_format(self.adapter).removesuffix("-srgb")
            ctx.configure(device=self.device, format=self.window_format, alpha_mode="opaque")
            native_display.Display(win._window).close()
            stats.update(layer_warm=True, window_ms=round((time.monotonic()-start)*1000))
            return win
        except Exception:
            win.close()
            raise

    def matches(self, surface, width, height):
        stats["prepared"] = self.shape == (surface, width, height)
        return stats["prepared"]


def prepare(adv):
    # Keep the receive and input workers responsive during bursts of Python
    # work. This changes only this viewer process, not system scheduling.
    sys.setswitchinterval(min(0.001, sys.getswitchinterval()))
    import bridge  # noqa: F401

    return Prepared(adv)
