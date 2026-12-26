"""Exercise the two SSH channel lifetimes with local socket pairs only."""

import socket
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def channels(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "plus"))
    import relay
    import startup_stream as stream

    calls = []
    peers = {}
    control = SimpleNamespace(opts=["control"])
    env = SimpleNamespace(
        calls=calls, peers=peers, fail=None, control=control, stream=stream
    )

    class VideoLink:
        opts = ["video"]

        def open_master(self):
            calls.append("open video")
            if env.fail == "master":
                raise ConnectionError("master")

        def close(self):
            calls.append("close video")

    def launch(cmd, *, stdin, stdout, stderr):
        assert stdin is stdout
        role = cmd[-1].split()[-2]
        calls.append((role, cmd[-3]))
        peer = peers[role] = stdin.dup()
        peer.settimeout(1)
        peer.sendall(b"BAD-PIPE\n" if env.fail == role else relay.READY)
        return SimpleNamespace(poll=lambda: 0)

    monkeypatch.setattr(stream, "Link", VideoLink)
    monkeypatch.setattr(stream, "peer_call", lambda role, path: role)
    monkeypatch.setattr(stream, "stats", {})
    monkeypatch.setattr(relay, "HOST", "example.invalid")
    monkeypatch.setattr(relay, "subprocess", SimpleNamespace(Popen=launch, DEVNULL=-3))
    try:
        yield env
    finally:
        for peer in peers.values():
            peer.close()


def test_retiring_assist_keeps_dedicated_video_and_feedback_alive(channels):
    c = channels
    video = c.stream.BurstVideo(c.control, 5901)
    try:
        assert c.calls == ["open video", ("assist", "control"), ("primary", "video")]
        video.settimeout(0.02)
        with pytest.raises(socket.timeout):
            video.recv_batch()
        assert c.stream.stats["assist"]
        video.io.retire()
        assert c.peers["assist"].recv(1) == b""
        assert not c.stream.stats["assist"]
        assert "close video" not in c.calls
        assert video.sendto(b"ping", ("example.invalid", 5901)) == 4
        assert c.peers["primary"].recv(6) == b"\x00\x04ping"
    finally:
        video.close()
    assert c.peers["primary"].recv(1) == b""
    assert c.calls.count("close video") == 1


def test_interrupted_helper_requests_replay_on_video_channel(channels):
    c = channels
    video = c.stream.BurstVideo(c.control, 5901)
    try:
        video.settimeout(0.05)
        c.peers["assist"].shutdown(socket.SHUT_WR)
        with pytest.raises(socket.timeout):
            video.recv_batch()
        assert c.stream.stats["assist_replay"] and not c.stream.stats["assist"]
        assert c.peers["primary"].recv(2) == b"\xff\xfe"
        assert "close video" not in c.calls
    finally:
        video.close()
    assert c.calls.count("close video") == 1


def test_disconnect_while_assisting_then_reconnect(channels):
    c = channels
    for attempt in (1, 2):
        video = c.stream.BurstVideo(c.control, 5901)
        assert c.stream.stats["assist"]
        video.close()
        video.close()
        assert not c.stream.stats["assist"]
        assert c.calls.count("close video") == c.calls.count("open video") == attempt
        for peer in c.peers.values():
            assert peer.recv(1) == b""
            peer.close()


@pytest.mark.parametrize("stage", ["master", "assist", "primary"])
def test_open_failure_closes_partial_channels_and_dedicated_master(channels, stage):
    c = channels
    c.fail = stage
    with pytest.raises(ConnectionError):
        c.stream.BurstVideo(c.control, 5901)
    assert c.calls.count("close video") == 1
    for peer in c.peers.values():
        assert peer.recv(1) == b""
