"""Reassemble complete original video datagrams from the startup SSH helpers."""

import os
import select
import struct
import socket
import threading
import time
from pathlib import Path
from relay import Channel, Media, Link, stats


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
        self.finish = finish
        self.closed_lock = threading.Lock()
        self.buffers = [bytearray(), bytearray()]
        self.high = [0, 0]
        self.want = 1
        self.pending = {}
        self.waiting = 0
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
                threading.Thread(
                    target=self.finish, name="iss-stop-aux", daemon=True
                ).start()

    def close(self):
        self.retire()
        self.primary.close()

    def consume(self, i, chunk):
        buf = self.buffers[i]
        buf.extend(chunk)
        pos = 0
        while len(buf) - pos >= 12:
            seq, n = struct.unpack_from("!QI", buf, pos)
            if n > 100000 or (not n and (not i or seq)):
                raise OSError("Invalid relay block")
            if len(buf) - pos < n + 12:
                break
            pos += 12
            if not n:
                self.control(struct.pack("!HQQ", 65535, *self.high))
                self.retire()
                break
            self.high[i] = max(self.high[i], seq)
            if seq >= self.want and seq not in self.pending:
                self.pending[seq] = bytes(memoryview(buf)[pos : pos + n])
                self.waiting += n
                if i:
                    stats["assist_bytes"] += n
            pos += n
        del buf[:pos]
        stats["reorder_peak"] = max(stats["reorder_peak"], self.waiting)

    def recv(self, size):
        timeout = self.primary.gettimeout()
        deadline = time.monotonic() + timeout if timeout is not None else None
        while self.want not in self.pending:
            if self.waiting > 10 * 1024**2:
                raise ConnectionError("Relay reorder limit reached")
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                raise socket.timeout
            channels = [self.primary]
            if self.side is not None:
                channels.append(self.side)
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
            piece = self.pending.pop(self.want)
            chunks.append(piece)
            length += len(piece)
            self.waiting -= len(piece)
            self.want += 1
        return b"".join(chunks)


class BurstVideo(Media):
    def __init__(self, link, port):
        assert port == 5901
        extra = Link()
        helper = None
        path = "/tmp/iss-aux-" + os.urandom(12).hex() + "/v"
        try:
            extra.open_master()
            helper = Channel(extra, "5901", peer_call("assist", path))
            super().__init__(link, port, peer_call("primary", path))
        except BaseException:
            if helper is not None:
                helper.close()
            extra.close()
            raise

        def finish():
            try:
                helper.close()
            finally:
                extra.close()

        self.io = Ordered(self.io, helper.io, self.writer, finish)
