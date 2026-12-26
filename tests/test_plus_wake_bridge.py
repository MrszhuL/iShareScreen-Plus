"""Plus recovery integration without windows, event taps, remotes or input injection."""

from pathlib import Path
import queue
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import glfw
import pytest

from isharescreen.proxy.media.quality_gate import FrameQualityGate
from isharescreen.proxy.session import Session

A = pytest.importorskip("AppKit")
pytest.importorskip("Quartz")


@pytest.fixture
def viewer(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "plus"))
    import bridge

    monkeypatch.setattr(bridge, "secure", lambda: False)
    monkeypatch.setattr(glfw, "window_should_close", lambda window: False)
    monkeypatch.setattr(bridge.relay, "stats", {})
    monkeypatch.setattr(bridge.motion, "counts", {"precise": 0})
    monkeypatch.setattr(bridge.pointer_guard, "stats", {"moves": 0})
    parent = SimpleNamespace(bundleIdentifier=lambda: "io.github.mrszhul.isharescreen-plus")
    launcher = SimpleNamespace(runningApplicationWithProcessIdentifier_=lambda pid: parent)
    monkeypatch.setattr(bridge, "A", SimpleNamespace(
        NSRunningApplication=launcher,
        **{name: getattr(A, name) for name in (
            "NSEventTypeKeyDown", "NSEventTypeFlagsChanged",
            "NSEventModifierFlagCommand", "NSEventModifierFlagControl",
            "NSEventModifierFlagOption",
        )},
    ))
    b = bridge.Bridge.__new__(bridge.Bridge)
    b.window = object()
    b.session = Session.__new__(Session)
    b.session._input = Mock()
    b.session._rctl = Mock()
    b.session._plus_frame_at = 1.0
    b.session._needs_post_layout_fir = False
    b.session._tx_wakeup = threading.Event()
    b.recovery = bridge.ScreenRecovery()
    b.woke = threading.Event()
    b.locked = b.drag_source = None
    b.moves = b.scrolls = b.pending_files = 0
    b.activity = b.manual_refresh = b.reconnecting = False
    b.busy = b.active_files = b.blocked = False
    b.shortcuts = bridge.Shortcuts(b, bridge.secure)
    b.trackpad = Mock()
    b.owns_window = lambda w: w is b.window
    b.keyboard, b.local = True, bridge.PIN
    b.keycodes = {44: glfw.KEY_SLASH}
    b.consumed = set()
    b.message = Mock()
    b.to_peer, b.from_peer = queue.Queue(), queue.SimpleQueue()
    b.poke = threading.Event()
    b.check_picture(True, 1.0)
    return b


@pytest.mark.parametrize("cancel", ["none", "blur", "locked", "stopped", "late", "secure"])
def test_remote_dictation_uses_two_complete_taps_only_in_active_session(viewer, monkeypatch, cancel):
    import bridge
    b = viewer
    b.ready = True
    b.locked = False
    b.held = set()
    b.command("dictate")
    assert not b.session.input.key_event.called
    b.voice = SimpleNamespace(cancel=threading.Event())
    b.voice_confirmed = True
    monkeypatch.setattr(bridge, "time", SimpleNamespace(monotonic=lambda: 1.5))
    b.command("dictate")
    b.command("dictate")
    b.check_picture(True, 1.55)
    assert b.session.input.key_event.call_count == 2
    if cancel == "locked":
        b.locked = True
    if cancel == "stopped":
        b.voice.cancel.set()
    if cancel == "secure":
        b.blocked = True
    b.check_picture(cancel != "blur", 2.0 if cancel == "late" else 1.64)
    b.check_picture(True, 2.4)
    pair = [(True, 0xFFE3), (False, 0xFFE3)]
    assert [c.args for c in b.session.input.key_event.call_args_list] == pair * (2 if cancel == "none" else 1)


@pytest.mark.parametrize("operation", ["move", "scroll", "click", "shift_slash"])
def test_input_after_idle_triggers_one_delayed_refresh(viewer, operation):
    import bridge
    b = viewer
    if operation == "move":
        bridge.pointer_guard.stats["moves"] += 1
    elif operation == "scroll":
        bridge.motion.counts["precise"] += 1
    elif operation == "click":
        b.mouse(glfw.PRESS, 0)
    else:
        event = SimpleNamespace(window=lambda: b.window, keyCode=lambda: 44,
                                modifierFlags=lambda: A.NSEventModifierFlagShift,
                                type=lambda: A.NSEventTypeKeyDown)
        assert b.native_key(event) is None
        event.type = lambda: A.NSEventTypeKeyUp
        assert b.native_key(event) is None
        assert not b.consumed
        assert [c.args for c in b.session.input.key_event.call_args_list] == [
            (True, ord("?")), (False, ord("?"))
        ]
    b.check_picture(True, 31.0)
    assert not b.activity and not b.session._tx_wakeup.is_set()
    b.check_picture(True, 31.5)
    assert b.session._tx_wakeup.is_set()
    b.session._tx_wakeup.clear()
    b.session._plus_frame_at = 31.6
    b.check_picture(True, 34.0)
    assert not b.session._tx_wakeup.is_set()


def test_wake_waits_for_focus_and_restores_estimator(viewer):
    b = viewer
    b.update("lock", True)
    b.session._rctl.estimator.set_locked.assert_called_once_with(True)
    b.check_picture(False, 2.0)
    b.woke.set()
    b.update("lock", False)
    b.session._rctl.estimator.set_locked.assert_called_with(False)
    b.check_picture(False, 3.0)
    b.check_picture(False, 4.0)
    assert not b.woke.is_set() and not b.session._tx_wakeup.is_set()
    b.session._rctl.estimator.resume.assert_called_once_with()
    b.check_picture(True, 4.1)
    b.check_picture(True, 4.7)
    assert b.session._tx_wakeup.is_set()


@pytest.mark.parametrize("kind", ["send", "receive", "drag"])
def test_file_completion_blocks_reconnect_until_last_result(viewer, capsys, kind):
    b = viewer
    assert b.request((kind, None, False))
    assert b.request((kind, None, False))
    b.update("file_done", None)
    assert b.pending_files == 1
    b.command("reconnect")
    assert not b.reconnecting
    b.update("file_done", None)
    b.active_files = True
    b.command("reconnect")
    assert not b.reconnecting
    b.active_files = False
    b.command("reconnect")
    b.command("reconnect")
    assert b.reconnecting and not b.request((kind, None, False))
    assert capsys.readouterr().out.splitlines() == ["iss-reconnect"]


def test_busy_transfer_prevents_automatic_reconnect(viewer):
    b = viewer
    b.auto_reconnect = True
    b.update("lock", True)
    b.woke.set()
    b.mouse(glfw.PRESS, 0)
    assert b.request(("receive", None, False))
    for now in (31, 31.5, 33.5, 38):
        b.check_picture(True, now)
    assert not b.reconnecting
    b.update("file_done", None)
    b.check_picture(True, 39)
    assert not b.reconnecting
    b.mouse(glfw.PRESS, 0)
    b.check_picture(True, 40)
    assert not b.reconnecting
    for now in (40.5, 42.5, 47):
        b.check_picture(True, now)
    assert b.reconnecting


def test_manual_refresh_delivers_one_fir_on_idle_tx_tick(viewer):
    s = viewer.session
    s._connected = True
    s._negotiation = object()
    s._observed_tile_count = 1
    s._decoder = SimpleNamespace(_gate=FrameQualityGate(1))
    s._last_video_pkt_t = s._last_publish_t = 1.0
    s._dpb_forceall_pending = False
    s._lost_pkts = s._tx_tick = 0
    s._send_fir_for_tile = Mock(return_value=True)
    s._send_heartbeat = s._send_rr_and_maybe_sr = Mock()
    s._drain_pending_nack = s._maybe_reanchor_d3d11va_avc = Mock()
    # Limit the real TX loop to one tick, even if a test double fails.
    s._stop_evt = Mock()
    s._stop_evt.is_set.side_effect = [False, True]
    s._maybe_poll_cursor = s._tx_wakeup.set
    viewer.command("refresh")
    viewer.check_picture(True, 31.0)
    assert s._needs_post_layout_fir and s._tx_wakeup.is_set()
    s._send_fir_for_tile.assert_not_called()
    s._tx_loop()
    assert not s._needs_post_layout_fir
    s._send_fir_for_tile.assert_called_once_with(0)


@pytest.mark.parametrize("kind,reply", [
    ("receive", {"protected": True}),
    ("drag", {"drag": []}),
    ("receive", {"paths": []}),
    ("file_result", {"ok": True}),
    ("file_result", {"ok": False}),
])
def test_peer_finishes_exactly_one_file_request(viewer, monkeypatch, kind, reply):
    """An empty reply or a final upload acknowledgement must unblock reconnect."""
    import bridge

    b = viewer
    b.focus = True
    b.clip = False
    b.stop = threading.Event()
    if kind == "file_result":
        assert b.request(("send", ["dummy"], False))
        b.to_peer.get_nowait()  # The worker already consumed the upload request.
        b.request_from_thread((kind, ["dummy"], False))
    else:
        assert b.request((kind, None, False))
    assert b.transfer_busy()

    def reply_once(req):
        b.stop.set()
        return reply

    link = Mock()
    link.connect.return_value = {"secure": False, "source": bridge.US}
    link.call.side_effect = reply_once
    monkeypatch.setattr(bridge, "Link", lambda existing: link)
    b.start()
    link.close.assert_called_once_with()
    events = []
    while not b.from_peer.empty():
        op, data = b.from_peer.get_nowait()
        events.append(op)
        if op == "file_done":
            b.update(op, data)
    assert "offline" not in events
    assert events.count("file_done") == 1
    assert not b.transfer_busy()
