"""Exercise both Plus receive paths without SSH or a network listener."""

from pathlib import Path
import socket
import threading
from types import SimpleNamespace

import pytest


def packet(payload):
    return len(payload).to_bytes(2, "big") + payload


@pytest.fixture
def stream(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "plus"))
    import startup_stream as arm

    monkeypatch.setattr(arm, "stats", {})
    primary, peer = socket.socketpair()
    side, helper = socket.socketpair()
    with primary, peer, side, helper:
        primary.settimeout(0.1)
        source = arm.Ordered(primary, side, threading.Lock(), side.close)
        media = arm.Media.__new__(arm.Media)
        media.io, media.port = source, 5901
        media.rx = bytearray()
        media.frames = media.bytes = 0

        def block(seq, data):
            return arm.BLOCK.pack(seq, len(data), 10.0) + data

        try:
            yield arm, peer, media, block
        finally:
            source.close()


def test_complete_block_skips_reordering_only_after_retirement(stream, monkeypatch):
    arm, peer, media, block = stream
    original = media.io.consume
    calls = []

    def observed(lane, data):
        calls.append(lane)
        original(lane, data)

    monkeypatch.setattr(media.io, "consume", observed)
    peer.sendall(block(1, packet(b"one")))
    assert media.recv_batch() == ([b"one"], 3)
    assert calls == [0]
    media.io.retire()
    monkeypatch.setattr(arm, "select", SimpleNamespace(select=pytest.fail))
    peer.sendall(block(2, packet(b"two") + packet(b"three")))
    assert media.recv_batch() == ([b"two", b"three"], 8)
    assert calls == [0]
    assert media.io.want == 3 and media.io.high[0] == 2
    assert media.io.transit.sample[0] is not None
    assert media.frames == 3 and media.bytes == 11


@pytest.mark.parametrize("split", [1, -1])
def test_partial_block_preserves_original_deadline_and_bytes(stream, monkeypatch, split):
    arm, peer, media, block = stream
    media.io.retire()
    data = block(1, packet(b"first"))
    peer.sendall(data[:split])
    clock = iter([10.0, 10.075])

    def select(reads, writes, errors, left):
        assert left == pytest.approx(0.025)
        return [], [], []

    with monkeypatch.context() as patch:
        patch.setattr(arm, "time", SimpleNamespace(monotonic=lambda: next(clock)))
        patch.setattr(arm, "select", SimpleNamespace(select=select))
        with pytest.raises(socket.timeout):
            media.recv_batch()
    peer.sendall(data[split:] + block(2, packet(b"second")))
    assert media.recv_batch() == ([b"first", b"second"], 11)
    assert media.io.want == 3 and not media.io.buffers[0]


def test_gap_and_duplicate_replay_after_retirement(stream):
    _, peer, media, block = stream
    media.io.retire()
    media.settimeout(0.02)
    peer.sendall(block(2, packet(b"two")))
    with pytest.raises(socket.timeout):
        media.recv_batch()
    peer.sendall(block(1, packet(b"one")) + block(2, packet(b"duplicate")))
    assert media.recv_batch() == ([b"one", b"two"], 6)
    assert not media.io.pending and media.io.waiting == 0
    assert media.io.want == 3


@pytest.mark.parametrize("length", [0, 100001])
def test_invalid_primary_block_is_not_delivered(stream, length):
    arm, peer, media, _ = stream
    media.io.retire()
    peer.sendall(arm.BLOCK.pack(1, length, 1.0))
    with pytest.raises(OSError, match="Invalid relay block"):
        media.recv_batch()


@pytest.mark.parametrize("truncated", [False, True])
def test_eof_is_not_a_datagram(stream, truncated):
    _, peer, media, block = stream
    media.io.retire()
    if truncated:
        peer.sendall(block(1, packet(b"tail"))[:-1])
    peer.shutdown(socket.SHUT_WR)
    with pytest.raises(ConnectionError, match="Video channel ended"):
        media.recv_batch()
    assert media.frames == media.bytes == 0


def test_mixed_reads_header_split_timeout_and_truncation(stream):
    _, peer, media, block = stream
    media.io.retire()
    media.settimeout(0.02)
    tail = packet(b"partial")
    peer.sendall(block(1, packet(b"a") + tail[:1]))
    assert media.recv_batch() == ([b"a"], 1)
    peer.sendall(block(2, tail[1:-1]))
    with pytest.raises(socket.timeout):
        media.recv_batch()
    assert media.rx == tail[:-1]
    peer.sendall(block(3, tail[-1:] + packet(b"") + packet(b"end")))
    assert media.recvfrom(3)[0] == b"par"
    assert media.recv_batch() == ([b"", b"end"], 3)
    assert not media.rx
    assert media.frames == 4 and media.bytes == 7
