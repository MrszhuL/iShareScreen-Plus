"""Reliable, paired-viewer-only transport. All screen data stays end-to-end
in its original protocol. Only the delivery of the packets changes.
"""

from pathlib import Path
import os, socket, subprocess, shlex, struct, threading
from transport import Link, SSH, DEST, HOST, LOGIN

BASE = Path(__file__).parent
STATE = Path.home() / "Library/Application Support/iShareScreen Plus Open"
ENABLED = STATE / "reliable.enabled"
stats = {"reliable": False}
READY = b"RFB-PIPE\n"


def stage(name):
    if name in ("starting SSH", "SSH established", "ready rfb", "connected"):
        print("iss-stage "+name,flush=True)
    if os.environ.get("ISS_MINI_TEST") == "1":
        try:
            (BASE / "stability" / "stage.txt").write_text(name)
        except OSError:
            pass


class Channel:
    def __init__(self, link, mode, script=None):
        source = script or (BASE / "relay_peer.py").read_text()
        assert mode in ("rfb", "5900", "5901")
        cmd = "/usr/bin/python3 -I -u -c " + shlex.quote(source) + " " + mode
        self.io, peer = socket.socketpair()
        try:
            self.io.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024 * 1024)
        except OSError:
            pass
        self.proc = None
        try:
            with peer:
                self.proc = subprocess.Popen(
                    [*SSH, *link.opts, DEST, cmd],
                    stdin=peer,
                    stdout=peer,
                    stderr=subprocess.DEVNULL,
                )
            self.io.settimeout(12)
            line = b""
            while len(line) < len(READY):
                part = self.io.recv(len(READY) - len(line))
                if not part:
                    raise ConnectionError("Screen channel unavailable")
                line += part
            stage("ready " + mode)
            if line != READY:
                raise ConnectionError("Wrong screen channel")
        except BaseException:
            self.close()
            raise

    def close(self):
        try:
            self.io.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.io.close()
        if self.proc and self.proc.poll() is None:
            try:
                self.proc.wait(timeout=0.45)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    pass

    def __getattr__(self, attr):
        return getattr(self.io, attr)

    def setsockopt(self, level, opt, value):
        if (level, opt) == (socket.IPPROTO_TCP, socket.TCP_NODELAY):
            return  # applied to the TCP connection on the peer
        return self.io.setsockopt(level, opt, value)


class Media(Channel):
    def __init__(self, link, port, script=None):
        super().__init__(link, str(port), script)
        self.port = port
        self.rx = bytearray()
        self.writer = threading.Lock()
        self.frames = self.bytes = 0

    def getsockname(self):
        return ("127.0.0.1", self.port)

    def sendto(self, payload, address):
        if address != (HOST, self.port) or len(payload) > 65507:
            raise OSError("Invalid screen-sharing destination")
        with self.writer:
            self.io.sendall(struct.pack("!H", len(payload)) + payload)
        return len(payload)

    def recv_batch(self):
        # A single read can contain many packets. Never wait for a second
        # packet once the first is available. Keep incomplete tails for the
        # next read and make exactly one copy of each complete datagram.
        rx = self.rx
        while True:
            pos = 0
            result = []
            while len(rx) - pos >= 2:
                size = (rx[pos] << 8) | rx[pos + 1]
                end = pos + size + 2
                if end > len(rx):
                    break
                result.append(bytes(memoryview(rx)[pos + 2:end]))
                pos = end
            if result:
                del rx[:pos]
                self.frames += len(result)
                self.bytes += pos - 2 * len(result)
                return result, pos - 2 * len(result)
            data = self.io.recv(65536)
            if not data:
                raise ConnectionError("Screen stream ended")
            rx.extend(data)

    def recvfrom(self, size):
        while True:
            if len(self.rx) >= 2:
                n = struct.unpack_from("!H", self.rx)[0]
                if len(self.rx) >= n + 2:
                    data = bytes(self.rx[2 : 2 + min(n, size)])
                    del self.rx[: n + 2]
                    self.frames += 1
                    self.bytes += len(data)
                    return data, (HOST, self.port)
            part = self.io.recv(65536)
            if not part:
                raise ConnectionError("Screen stream ended")
            self.rx.extend(part)


class Connections:
    # Scope routing to the two screen sharing modules in this viewer only.
    def __init__(self, link):
        self.link = link

    def __getattr__(self, attr):
        return getattr(socket, attr)

    def create_connection(self, address, timeout=15):
        if address != (HOST, 5900):
            raise OSError("Unexpected host")
        c = Channel(self.link, "rfb")
        c.settimeout(timeout)
        return c


def install():
    if not ENABLED.is_file():
        return
    from isharescreen.proxy.session import Session
    from isharescreen.proxy.protocol import negotiation, rfb

    connect = Session.connect
    close = Session.close
    bind = Session._bind_udp

    def begin(s):
        if (
            s._config.host != HOST
            or s._config.username != LOGIN
            or s._config.port != 5900
            or getattr(s, "_relay_link", None)
            or os.getenv("ISS_MINI_DESKTOP") != "1"
        ):
            return connect(s)
        link = Link()
        s._relay_link = link
        try:
            stage("starting SSH")
            link.open_master()
            stage("SSH established")
            s._share_sock = link.sock
            def relay_socket(addr, port):
                if port == 5901 and (STATE / "startup-assist.enabled").is_file():
                    from startup_stream import BurstVideo
                    return BurstVideo(link, port)
                return Media(link, port)

            s._bind_udp = relay_socket
            proxy = Connections(link)
            negotiation.socket = rfb.socket = proxy
            stats["reliable"] = True
            result = connect(s)
            stage("connected")
            return result
        except BaseException as exc:
            import traceback

            stage(
                type(exc).__name__
                + " "
                + str(
                    [
                        (Path(f.filename).name, f.name, f.lineno)
                        for f in traceback.extract_tb(exc.__traceback__)[-5:]
                    ]
                )
            )
            finish(s)
            raise

    def finish(s):
        try:
            return close(s)
        finally:
            link = getattr(s, "_relay_link", None)
            if link:
                negotiation.socket = rfb.socket = socket
                s._bind_udp = bind
                s._share_sock = None
                s._relay_link = None
                link.close()

    Session.connect = begin
    Session.close = finish
