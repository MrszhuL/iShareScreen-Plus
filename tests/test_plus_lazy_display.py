"""Native display handoff and CPU fallback without a remote Mac or visible window."""

import gc
import threading
from types import SimpleNamespace
import weakref

import pytest

from isharescreen.frontend.desktop import app
from isharescreen.proxy.media import vtdecode as vt
from isharescreen.proxy.media.tiles import TileFrame
from isharescreen.proxy.session import Session


class Buffer:
    def __init__(self, fmt=vt._NV12_FMT):
        self.fmt = fmt
        self.locks = self.unlocks = 0
        self.planes = [bytearray([53]) * 32, bytearray([102, 153]) * 16]


@pytest.fixture
def decoder(monkeypatch):
    def lock(buf, flags):
        buf.locks += 1
        return 0

    def unlock(buf, flags):
        buf.unlocks += 1

    api = SimpleNamespace(
        CVPixelBufferLockBaseAddress=lock,
        CVPixelBufferUnlockBaseAddress=unlock,
        CVPixelBufferGetWidth=lambda b: 4,
        CVPixelBufferGetHeight=lambda b: 4,
        CVPixelBufferGetPlaneCount=lambda b: 2,
        CVPixelBufferGetPixelFormatType=lambda b: b.fmt,
        CVPixelBufferGetWidthOfPlane=lambda b, i: 2 if b.fmt == vt._NV12_FMT and i else 4,
        CVPixelBufferGetHeightOfPlane=lambda b, i: 2 if b.fmt == vt._NV12_FMT and i else 4,
        CVPixelBufferGetBytesPerRowOfPlane=lambda b, i: 8,
        CVPixelBufferGetBaseAddressOfPlane=lambda b, i: SimpleNamespace(
            as_buffer=lambda n: memoryview(b.planes[i])[:n]),
    )
    monkeypatch.setattr(vt, "_Q", api, raising=False)
    monkeypatch.setattr(vt, "_VT_OK", True)

    def make(tiles=1):
        d = vt.VTHevcDecoder(tiles)
        d._allow_nv12 = True
        return d

    return make


def test_native_keeps_latest_buffer_without_locking_or_leaking(decoder):
    d = decoder()
    d.set_native_display(True)
    first, last = Buffer(), Buffer()
    ref, last_ref = weakref.ref(first), weakref.ref(last)
    d._on_decoded(0, 1, 0, first)
    del first
    assert ref() is not None and ref().locks == 0
    d._on_decoded(0, 2, 0, last)
    d._on_decoded(0, 1, 0, Buffer())  # late completion must not replace newer output
    frame = d.get_frame(0)
    assert frame.owner.buf is last and last.locks == 0
    assert (frame.width, frame.height) == (4, 4)
    assert d.get_frame(0) is None
    d.close()
    del frame, last
    gc.collect()
    assert ref() is None and last_ref() is None


@pytest.mark.parametrize("tiles,native,fmt", [
    (1, False, vt._NV12_FMT),
    (2, True, vt._NV12_FMT),
    (1, True, vt._NV24_FMT),
])
def test_other_consumers_keep_their_cpu_planes(decoder, tiles, native, fmt):
    d = decoder(tiles)
    d.set_native_display(native)
    buf = Buffer(fmt)
    frame = d._cvbuf_to_tile(buf)
    assert isinstance(frame, TileFrame) and buf.locks == 1
    assert d.frame_for_upload(frame) is frame
    assert frame.y[0] == 53 and frame.u[0] == 102
    del frame
    gc.collect()
    assert buf.unlocks == 1


def test_fallback_maps_same_buffer_and_inflight_frame_with_padded_rows(decoder):
    d = decoder()
    d.set_native_display(True)
    buf, pending = Buffer(), Buffer()
    current = d._cvbuf_to_tile(buf)
    inflight = d._cvbuf_to_tile(pending)
    d.set_native_display(False)
    mapped = d.frame_for_upload(current)
    assert mapped.owner.buf is buf and buf.locks == 1
    assert d.frame_for_upload(inflight).owner.buf is pending and pending.locks == 1
    assert isinstance(d._cvbuf_to_tile(Buffer()), TileFrame)

    r = app.Renderer.__new__(app.Renderer)
    r._h = 4
    r._mode = "biplanar"
    r._content_w = r._content_h = 0
    r._dbg_tiles = {}
    r._y_tex, r._uv_tex = "y", "uv"
    writes = []

    def write(target, data, layout, extent):
        writes.append((target["texture"], layout["bytes_per_row"], extent, bytes(data[0, :2])))

    r._device = SimpleNamespace(queue=SimpleNamespace(write_texture=write))
    r.upload_tile(0, mapped, 4)
    assert writes == [("y", 8, (4, 4, 1), bytes([53, 53])),
                      ("uv", 8, (2, 2, 1), bytes([102, 153]))]
    plane = mapped.u
    del mapped, current
    d.close()
    gc.collect()
    assert buf.unlocks == 0 and plane.readonly and plane[0] == 102
    del plane
    gc.collect()
    assert buf.unlocks == pending.unlocks == 1


def test_fallback_handles_lock_and_plane_failure(decoder, monkeypatch):
    d = decoder()
    d.set_native_display(True)
    buf = Buffer()
    frame = d._cvbuf_to_tile(buf)
    d.set_native_display(False)
    monkeypatch.setattr(vt._Q, "CVPixelBufferGetBaseAddressOfPlane", lambda *args: None)
    assert d.frame_for_upload(frame) is None
    gc.collect()
    assert buf.locks == buf.unlocks == 1
    monkeypatch.setattr(vt._Q, "CVPixelBufferLockBaseAddress", lambda *args: -1)
    assert d.frame_for_upload(frame) is None
    assert buf.unlocks == 1


@pytest.mark.parametrize("native,pending,expected", [
    (False, False, .005), (True, False, 1 / 60), (True, True, .002),
])
def test_wait_is_interruptible_and_respects_pending_deadline(monkeypatch, native, pending, expected):
    s = Session.__new__(Session)
    s._fresh_evt = threading.Event()
    waits = []

    def wait(timeout):
        waits.append(timeout)
        s._fresh_evt.set()  # simulated decoder wakeup during the GLFW wait

    monkeypatch.setattr(app.glfw, "wait_events_timeout", wait)
    monkeypatch.setattr(app, "time", SimpleNamespace(monotonic=lambda: 1.0))
    s._fresh_evt.set()
    app._wait_for_tile(s, native, pending, 1.002)
    assert waits == []
    app._wait_for_tile(s, native, pending, 1.002)
    assert waits == pytest.approx([expected])
    assert s._fresh_evt.is_set() is not native
