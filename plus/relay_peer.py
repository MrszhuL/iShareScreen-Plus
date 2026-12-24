"""One foreground SSH stdio channel for this Mac's own screen-sharing service.

TCP is the unchanged RFB stream. UDP is a sequence of length-prefixed messages.
No external listeners, files, logging, stored credentials or remote installation.
"""

import os
import select
import socket
import struct
import subprocess
import sys


def write(data):
    view = memoryview(data)
    while view:
        n = os.write(1, view)
        if not n:
            raise EOFError
        view = view[n:]


def own_address():
    # Select another address of the same host so the client and the service
    # can each own the fixed media ports. The kernel routes this locally.
    for interface in ("en0", "en1"):
        result = subprocess.run(
            ["/usr/sbin/ipconfig", "getifaddr", interface],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        if result.returncode == 0:
            ip = result.stdout.decode("ascii").strip()
            socket.inet_pton(socket.AF_INET, ip)
            return ip
    raise OSError("No local IPv4")


def pipe_tcp(ip):
    with socket.socket() as service:
        service.settimeout(6)
        service.bind(("127.0.0.1", 0))
        service.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        service.connect((ip, 5900))
        service.settimeout(None)
        write(b"RFB-PIPE\n")
        while True:
            ready, _, _ = select.select([0, service], [], [])
            if 0 in ready:
                chunk = os.read(0, 65536)
                if not chunk:
                    return
                service.sendall(chunk)
            if service in ready:
                chunk = service.recv(65536)
                if not chunk:
                    return
                write(chunk)


def pipe_media(ip, port):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as service:
        service.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 * 1024**2)
        service.bind(("127.0.0.1", port))
        service.connect((ip, port))
        write(b"RFB-PIPE\n")
        # Never block inbound feedback on the SSH output pipe. Drain inline
        # bursts even while the local SSH process is briefly backpressured.
        os.set_blocking(1, False)
        outgoing = bytearray()
        max_staging = 2 * 1024**2
        pending = bytearray()
        while True:
            readers = [0, service] if len(outgoing) < max_staging else [0]
            ready, writable, _ = select.select(readers, [1] if outgoing else [], [])
            if 0 in ready:
                chunk = os.read(0, 65536)
                if not chunk:
                    return
                pending.extend(chunk)
                while len(pending) >= 2:
                    n = struct.unpack_from("!H", pending)[0]
                    if len(pending) < n + 2:
                        break
                    try:
                        service.send(pending[2 : n + 2])
                    except ConnectionRefusedError:
                        pass  # the host binds after the media handshake
                    del pending[: n + 2]
            if service in ready:
                # Batch only datagrams that are already available. No timer.
                for _ in range(24):
                    try:
                        pkt = service.recv(65536, socket.MSG_DONTWAIT)
                    except (BlockingIOError, ConnectionRefusedError):
                        break
                    outgoing.extend(struct.pack("!H", len(pkt)))
                    outgoing.extend(pkt)
                    if len(outgoing) >= max_staging:
                        break
            if outgoing and (writable or service in ready):
                try:
                    used = os.write(1, memoryview(outgoing)[:65536])
                except BlockingIOError:
                    continue
                if not used:
                    return
                del outgoing[:used]


def run():
    mode = sys.argv[1]
    ip = own_address()
    if mode == "rfb":
        pipe_tcp(ip)
    elif mode in ("5900", "5901"):
        pipe_media(ip, int(mode))
    else:
        raise ValueError("Unexpected channel")


if __name__ == "__main__":
    try:
        run()
    except (EOFError, BrokenPipeError, ConnectionResetError):
        pass
