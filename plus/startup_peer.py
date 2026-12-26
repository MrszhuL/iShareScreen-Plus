"""Optional second SSH stdout for the opening video burst. Runs from stdin
script text with the regular peer helpers. Never binds an external TCP port."""

if "write" not in globals():
    from relay_peer import write, own_address

import time
from collections import deque
import os
import socket
import struct
import select

# Private SSH framing only. The HEVC/RTP datagram remains unchanged.
BLOCK = struct.Struct("!QId")  # sequence, byte count, sender monotonic time


def assist(path):
    # A randomly named, user-private Unix socket only exists for rendezvous.
    folder = os.path.dirname(path)
    os.mkdir(folder, 0o700)
    try:
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(path)
            listener.listen(1)
            listener.settimeout(12)
            write(b"RFB-PIPE\n")
            pipe, _ = listener.accept()
    finally:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        os.rmdir(folder)
    with pipe:
        while True:
            ready, _, _ = select.select([0, pipe], [], [], 45)
            if not ready or 0 in ready:
                return
            block = pipe.recv(65536)
            if not block:
                return
            write(block)


def split_video(service, side, seconds=25):
    # Length-prefixed, complete SRTP datagrams are grouped only if already
    # readable. Sequence tags are for local reassembly, outside SRTP.
    os.set_blocking(1, False)
    side.setblocking(False)
    write(b"RFB-PIPE\n")
    lanes = [1, side.fileno()]
    output = [bytearray(), bytearray()]
    outstanding = [deque(), deque()]
    flight = [0, 0]
    ended = False
    incoming = bytearray()
    serial = 1
    cutoff = None
    last_ack = time.monotonic()

    def finish_side():
        nonlocal ended
        if not ended:
            ended = True
            output[1].extend(BLOCK.pack(0, 0, 0.0))

    def fallback():
        # A broken secondary requests replay on the original SSH connection.
        nonlocal ended
        ended = True
        output[1].clear()
        for _, block in outstanding[1]:
            output[0].extend(block)
        outstanding[1].clear()
        flight[1] = 0
        side.close()

    while True:
        now = time.monotonic()
        if cutoff and (now >= cutoff or now - last_ack > 3):
            finish_side()
        if ended and not output[1] and side.fileno() >= 0:
            side.close()
        bounded = sum(map(len, output)) < 2 * 1024**2
        reads = [0, service] if bounded else [0]
        writes = [lanes[i] for i in (0, 1) if output[i]]
        ready, writable, _ = select.select(reads, writes, [], 0.25)
        if 0 in ready:
            chunk = os.read(0, 65536)
            if not chunk:
                return
            incoming.extend(chunk)
            while len(incoming) >= 2:
                n = struct.unpack_from("!H", incoming)[0]
                if n == 65534:
                    fallback()
                    del incoming[:2]
                    continue
                if n == 65535:
                    if len(incoming) < 18:
                        break
                    for i, ack in enumerate(struct.unpack_from("!QQ", incoming, 2)):
                        while outstanding[i] and outstanding[i][0][0] <= ack:
                            flight[i] -= len(outstanding[i].popleft()[1])
                    del incoming[:18]
                    last_ack = time.monotonic()
                    continue
                if len(incoming) < n + 2:
                    break
                try:
                    service.send(incoming[2 : 2 + n])
                except ConnectionRefusedError:
                    pass
                del incoming[: 2 + n]
        if service in ready:
            data = bytearray()
            for _ in range(18):
                try:
                    pkt = service.recv(65536, socket.MSG_DONTWAIT)
                except (BlockingIOError, ConnectionRefusedError):
                    break
                data.extend(struct.pack("!H", len(pkt)))
                data.extend(pkt)
                if len(data) >= 24000:
                    break
            if data:
                if cutoff is None:
                    last_ack = time.monotonic()
                    cutoff = last_ack + seconds
                if sum(flight) >= 5 * 1024**2:
                    finish_side()
                # Small moves and idle frames use the primary. Split only
                # once the primary has a burst in flight, preferring the
                # lane with fewer unacknowledged bytes.
                idx = int(not ended and flight[0] > flight[1] + 32768)
                block = BLOCK.pack(serial, len(data), time.monotonic()) + data
                output[idx].extend(block)
                if not ended:
                    outstanding[idx].append((serial, block))
                    flight[idx] += len(block)
                serial += 1
        for i in (0, 1):
            if not output[i] or (lanes[i] not in writable and service not in ready):
                continue
            try:
                n = os.write(lanes[i], output[i][:65536])
            except BlockingIOError:
                continue
            except OSError:
                if not i:
                    raise
                fallback()
                continue
            if not n:
                return
            del output[i][:n]


def primary(path):
    ip = own_address()
    with (
        socket.socket(socket.AF_UNIX) as side,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as service,
    ):
        side.connect(path)
        service.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 * 1024**2)
        service.bind(("127.0.0.1", 5901))
        service.connect((ip, 5901))
        split_video(service, side)
