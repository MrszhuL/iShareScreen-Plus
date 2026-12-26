"""Local pipes and synthetic silence only. No microphone or network access."""
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import pytest


@pytest.fixture
def voice(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "plus"))
    import voice
    return voice


def fake_peer(message):
    return subprocess.Popen(
        [sys.executable, "-I", "-u", "-c",
         f"import sys;print({message!r});sys.stdin.buffer.read()"],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
    )


def test_no_link_no_capture(voice, monkeypatch):
    monkeypatch.setattr(voice, "permission", lambda *_: pytest.fail("unexpected prompt"))
    with pytest.raises(voice.VoiceError):
        voice.receiver(None)


@pytest.mark.parametrize("answer,route", [
    ("READY", "direct"), ("ISOLATED", "private"), ("GUARDED", "guarded"),
])
def test_private_and_fallback_device_handshake(voice, answer, route):
    with fake_peer(answer) as peer:
        assert voice.wait_ready(peer, threading.Event())
        assert peer.blackhole_route == route
        peer.stdin.close()


def test_short_ssh_command_and_exact_source_prefix(voice, monkeypatch):
    from unittest.mock import Mock
    child = Mock()
    source = Path(voice.__file__).with_name("MicrophonePeer.swift").read_bytes()
    child.stdin.write.return_value = len(source)
    popen = Mock(return_value=child)
    monkeypatch.setattr(voice.subprocess, "Popen", popen)
    assert voice.receiver("test-socket") is child
    command = popen.call_args.args[0][-1]
    assert len(command) < 160 and f"bs=1 count={len(source)} " in command
    child.stdin.write.assert_called_once_with(source)
    child.stdin.write.return_value = 1
    with pytest.raises(voice.VoiceError, match="未能启动"):
        voice.receiver("test-socket")
    child.terminate.assert_called_once()
    child.wait.assert_called_once()


@pytest.mark.parametrize("response,auth", [("NO_DEVICE", 1), ("ERROR", 1), ("READY", -1)])
def test_required_device_and_consent(voice, monkeypatch, response, auth):
    notices = []
    prompts = []
    monkeypatch.setattr(voice, "receiver", lambda _: fake_peer(response))
    monkeypatch.setattr(voice, "permission", lambda ask: prompts.append(ask) or auth)
    monkeypatch.setattr(voice, "microphone", lambda *_: pytest.fail("unexpected capture"))
    mic = voice.Voice("socket", lambda *args: notices.append(args))
    mic._run()
    assert len(notices) == 1 and notices[0][0] == "off" and notices[0][1]
    assert prompts == ([True] if response == "READY" else [])


def test_cancel_during_permission_request(voice, monkeypatch):
    notices = []
    prompted = threading.Event()
    monkeypatch.setattr(voice, "receiver", lambda _: fake_peer("READY"))
    monkeypatch.setattr(voice, "permission", lambda _: prompted.set() or 0)
    monkeypatch.setattr(voice, "microphone", lambda *_: pytest.fail("unexpected capture"))
    mic = voice.Voice("socket", lambda *args: notices.append(args))
    mic.start()
    assert prompted.wait(3)
    mic.stop()
    mic.thread.join(timeout=2)
    assert notices == [("permission", None), ("off", None)]


def test_synthetic_stream_stop_and_bounded_buffer(voice, monkeypatch, tmp_path):
    notices = queue.Queue()
    peer_count = tmp_path / "count"
    peer = subprocess.Popen(
        [sys.executable, "-I", "-u", "-c",
         "import sys;print('READY');b=sys.stdin.buffer.read(3840);"
         "print('QUIET');b+=sys.stdin.buffer.read();"
         "open(sys.argv[1], 'w').write(str(len(b)))", str(peer_count)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
    )
    closed = threading.Event()

    class Input:
        active = True

        def __init__(self, callback):
            self.capture = callback

        def __enter__(self):
            for _ in range(40):
                self.capture(bytes(960), 480, None, None)
            return self

        def __exit__(self, *_):
            closed.set()

    monkeypatch.setattr(voice, "receiver", lambda _: peer)
    monkeypatch.setattr(voice, "permission", lambda _: 1)
    monkeypatch.setattr(voice, "microphone", Input)
    mic = voice.Voice("socket", lambda *args: notices.put(args))
    mic.start()
    assert notices.get(timeout=3) == ("sending", None)
    assert notices.get(timeout=3) == ("quiet", None)
    time.sleep(.12)
    mic.stop()
    mic.thread.join(timeout=2)
    assert closed.is_set() and notices.get(timeout=1) == ("off", None)
    assert int(peer_count.read_text()) == 4 * 960
    assert peer.returncode == 0


def test_remote_render_feedback(voice, monkeypatch):
    import os
    notices = []
    clock = [10.]
    monkeypatch.setattr(voice, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    r, w = os.pipe()
    with os.fdopen(r, "rb") as reader, os.fdopen(w, "wb", buffering=0) as writer:
        feedback = voice.RenderFeedback(SimpleNamespace(stdout=reader), lambda *v: notices.append(v))
        writer.write(b"QUI")
        feedback.poll()
        assert not notices
        writer.write(b"ET\n")
        feedback.poll()
        writer.write(b"QUIET\nPLAY\n")
        feedback.poll()
        writer.write(b"PLAY\n")
        clock[0] += 3
        feedback.poll()
        assert notices == [("quiet", None), ("live", None)]
        clock[0] += 3
        feedback.poll()
        clock[0] += 2
        with pytest.raises(voice.VoiceError, match="未确认"):
            feedback.poll()
        writer.write(b"ERROR\n")
        with pytest.raises(voice.VoiceError, match="无效"):
            feedback.poll()


@pytest.mark.parametrize("locked, expected", [(True, "locked"), (None, "unknown")])
def test_bridge_per_session_off_and_lock(voice, monkeypatch, locked, expected):
    pytest.importorskip("AppKit")
    import bridge
    from unittest.mock import Mock
    b = bridge.Bridge.__new__(bridge.Bridge)
    assert b.voice is None
    b.ready, b.locked, b.reconnecting = True, False, False
    b.items = {"audio": Mock()}
    b.link = SimpleNamespace(sock="socket")
    b.session = SimpleNamespace(_audio_user_mute=False, _rctl=None)
    b.message = Mock()
    b.top = Mock()
    b.from_peer = queue.SimpleQueue()
    b.command("audio")
    assert b.session._audio_user_mute
    b.command("audio")
    assert not b.session._audio_user_mute
    mock = Mock()
    mock.return_value.cancel = threading.Event()
    mock.return_value.stop.side_effect = mock.return_value.cancel.set
    b.mic_control = Mock()
    monkeypatch.setattr(bridge, "Voice", mock)
    b.command("voice")
    mock.return_value.start.assert_called_once()
    for state in ("permission", "sending", "quiet", "live"):
        b.update("voice", (state, None))
        assert b.mic_control.show.call_args.args[0] == state
        if state in ("quiet", "live"):
            assert bridge.relay.stats["mic_state"] == "connected"
        b.top.setTitle_.assert_not_called()
    b.update("lock", locked)
    mock.return_value.stop.assert_called_once()
    b.update("voice", ("quiet", None))
    assert b.mic_control.show.call_args.args[0] == "live"
    b.update("voice", ("off", None))
    assert b.mic_control.show.call_args.args[0] == expected
    b.command("voice")
    assert b.voice is None and mock.call_count == 1
    assert b.mic_control.show.call_args.args[0] == expected
    b.update("lock", False)
    assert b.mic_control.show.call_args.args[0] == "off"


@pytest.mark.parametrize("muted", [True, False])
@pytest.mark.parametrize("error", [None, "连接中断"])
def test_worker_mutes_before_ui_and_restores_manual_choice(voice, muted, error):
    pytest.importorskip("AppKit")
    import bridge
    from unittest.mock import Mock, call

    class Sink:
        set_microphone_sharing = Mock()
        def feed(self, pcm):
            pass

    sink = Sink()
    b = bridge.Bridge.__new__(bridge.Bridge)
    b.from_peer = queue.SimpleQueue()
    b.session = SimpleNamespace(_audio_user_mute=muted, _aac=True, _audio_callback=sink.feed)
    b.voice = SimpleNamespace(cancel=threading.Event())
    b.locked = False
    b.items = {"audio": Mock()}
    b.message = Mock()
    b.voice_event("sending", None)
    sink.set_microphone_sharing.assert_called_once_with(True)
    b.update(*b.from_peer.get_nowait())
    b.items["audio"].setEnabled_.assert_called_with(False)
    b.voice_event("off", error)
    assert sink.set_microphone_sharing.call_args_list == [call(True), call(False)]
    b.update(*b.from_peer.get_nowait())
    assert b.session._audio_user_mute is muted
    b.items["audio"].setState_.assert_called_with(int(not muted))
    b.items["audio"].setEnabled_.assert_called_with(True)
