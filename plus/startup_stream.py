"""Reassemble complete original video datagrams from the startup SSH helpers."""

import os
import select
import struct
import socket
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from relay import Channel, Media, Link, stats
from recovery import TransitDelay
from startup_peer import BLOCK


def peer_call(name, path):
    here = Path(__file__).parent
    base = (here / "relay_peer.py").read_text().split('if __name__ == "__main__"')[0]
    return (
        base
        + "\n"
        + (here / "startup_peer.py").read_text()
        + "\n"
        + name
        + "("
        + repr(path)
        + ")\n"
    )


class Ordered:
    def __init__(self, primary, side, lock, finish):
        self.primary = primary
        self.side = side
        self.lock = lock
        self.cleanup = threading.Thread(target=finish, name="iss-stop-aux", daemon=True)
        self.closed_lock = threading.Lock()
        self.buffers = [bytearray(), bytearray()]
        self.high = [0, 0]
        self.want = 1
        self.pending = {}
        self.waiting = 0
        self.transit = TransitDelay()
        self.last_ack = time.monotonic()
        stats.update(assist=True, assist_bytes=0, assist_replay=False, reorder_peak=0)

    def __getattr__(self, name):
        return getattr(self.primary, name)

    def control(self, data):
        with self.lock:
            self.primary.sendall(data)

    def retire(self):
        with self.closed_lock:
            if self.side is not None:
                self.side = None
                stats["assist"] = False
                self.cleanup.start()

    def close(self):
        self.retire()
        self.primary.close()
        # Let the helper release its channel before the session exits the
        # shared control master. Normal retirement never blocks video reads.
        self.cleanup.join(timeout=2)

    def consume(self, i, chunk):
        buf = self.buffers[i]
        buf.extend(chunk)
        pos = 0
        while len(buf) - pos >= BLOCK.size:
            seq, n, sent = BLOCK.unpack_from(buf, pos)
            if n > 100000 or (not n and (not i or seq)):
                raise OSError("Invalid relay block")
            if len(buf) - pos < n + BLOCK.size:
                break
            pos += BLOCK.size
            if not n:
                self.control(struct.pack("!HQQ", 65535, *self.high))
                self.retire()
                break
            self.high[i] = max(self.high[i], seq)
            if seq >= self.want and seq not in self.pending:
                self.pending[seq] = (sent, bytes(memoryview(buf)[pos : pos + n]))
                self.waiting += n
                if i:
                    stats["assist_bytes"] += n
            pos += n
        del buf[:pos]
        stats["reorder_peak"] = max(stats["reorder_peak"], self.waiting)

    def recv(self, size):
        timeout = self.primary.gettimeout()
        deadline = time.monotonic() + timeout if timeout is not None else None
        # After startup, a socket with a timeout already waits for readability.
        # Only bypass the reorder buffer for one complete, expected block.
        if (self.side is None and not self.pending and not self.buffers[0]
                and timeout != 0 and size > 0):
            chunk = self.primary.recv(65536)
            if not chunk:
                raise ConnectionError("Video channel ended")
            if len(chunk) >= BLOCK.size:
                seq, n, sent = BLOCK.unpack_from(chunk)
                if seq == self.want and n and len(chunk) == BLOCK.size + n:
                    self.high[0] = seq
                    self.want += 1
                    self.transit.observe(sent, time.monotonic())
                    return chunk[BLOCK.size:]
            # Split or coalesced blocks and replays retain the original deadline.
            self.consume(0, chunk)
        while self.want not in self.pending:
            if self.waiting > 10 * 1024**2:
                raise ConnectionError("Relay reorder limit reached")
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                raise socket.timeout
            channels = [self.primary]
            side = self.side
            if side is not None:
                channels.append(side)
            try:
                ready, _, _ = select.select(channels, [], [], left)
            except ValueError as e:
                raise ConnectionError("Viewer closed") from e
            if not ready:
                raise socket.timeout
            for i, ch in enumerate(channels):
                if ch not in ready:
                    continue
                try:
                    chunk = ch.recv(65536)
                except (BlockingIOError, socket.timeout):
                    continue
                except OSError:
                    if not i:
                        raise
                    chunk = b""
                if not chunk:
                    if not i:
                        raise ConnectionError("Video channel ended")
                    self.control(struct.pack("!H", 65534))
                    stats["assist_replay"] = True
                    self.retire()
                    continue
                self.consume(i, chunk)
            now = time.monotonic()
            if self.side is not None and now - self.last_ack >= 0.010:
                self.last_ack = now
                self.control(struct.pack("!HQQ", 65535, *self.high))
        chunks = []
        length = 0
        while self.want in self.pending and length < size:
            sent, piece = self.pending.pop(self.want)
            self.transit.observe(sent, time.monotonic())
            chunks.append(piece)
            length += len(piece)
            self.waiting -= len(piece)
            self.want += 1
        return b"".join(chunks)


class BurstVideo(Media):
    def __init__(self, link, port, video=None):
        assert port == 5901
        self._video_link = None
        path = "/tmp/iss-aux-" + os.urandom(12).hex() + "/v"
        # A session can lend its warmed video master across channel rebinds.
        # Standalone callers still get a dedicated, channel-owned master.
        own_video = video is None
        with ExitStack() as rollback:
            if own_video:
                video = Link()
                rollback.callback(video.close)
                video.open_master()
            helper = Channel(link, "5901", peer_call("assist", path))
            rollback.callback(helper.close)
            helper.io.setblocking(False)
            super().__init__(video, port, peer_call("primary", path))
            rollback.callback(super().close)
            self.io = Ordered(self.io, helper.io, self.writer, helper.close)
            if own_video:
                self._video_link = video
            rollback.pop_all()

    def close(self):
        # Channel.__init__ also calls close on a failed handshake. Until
        # construction succeeds, rollback owns any locally created master.
        try:
            super().close()
        finally:
            video, self._video_link = self._video_link, None
            if video is not None:
                video.close()
