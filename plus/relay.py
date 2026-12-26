"""Reliable, paired-viewer-only transport. All screen data stays end-to-end
in its original protocol. Only the delivery of the packets changes.
"""

from concurrent.futures import CancelledError, ThreadPoolExecutor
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
        # packet once the first is available. Slice the incoming bytes directly
        # unless a split packet or a previous recvfrom left buffered data.
        rx = self.rx
        while True:
            if len(rx) >= 2 and len(rx) >= 2 + ((rx[0] << 8) | rx[1]):
                data = bytes(rx)
                rx.clear()
            else:
                data = self.io.recv(65536)
                if not data:
                    raise ConnectionError("Screen stream ended")
                if rx:
                    rx.extend(data)
                    continue
            pos = 0
            result = []
            count = len(data)
            while count - pos >= 2:
                size = (data[pos] << 8) | data[pos + 1]
                end = pos + size + 2
                if end > count:
                    break
                result.append(data[pos + 2:end])
                pos = end
            if pos < count:
                rx.extend(data[pos:])
            if result:
                payload = pos - 2 * len(result)
                self.frames += len(result)
                self.bytes += payload
                return result, payload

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


def _open_master():
    link = Link()
    try:
        link.open_master()
        return link
    except BaseException:
        link.close()
        raise


def _close_ready(job):
    if not job.cancelled() and job.exception() is None:
        job.result().close()


def _discard_pending(s):
    # A cancelled window must not wait for SSH. Running jobs close their own
    # links on completion, including those finishing after a new connection.
    jobs = getattr(s, "_relay_jobs", {})
    while jobs:
        _, job = jobs.popitem()
        if not job.cancel():
            job.add_done_callback(_close_ready)


def _take_master(s, port):
    jobs = getattr(s, "_relay_jobs", {})
    job = jobs.get(port)
    if job is None:
        return _open_master()
    link = job.result()
    if jobs.pop(port, None) is not job:
        raise CancelledError()  # close() discarded the job while waiting
    return link


def install():
    if not ENABLED.is_file():
        return
    from isharescreen.proxy.session import Session
    from isharescreen.proxy.protocol import negotiation, rfb

    connect = Session.connect
    close = Session.close
    bind = Session._bind_udp

    def eligible(s):
        return (
            s._config.host == HOST
            and s._config.username == LOGIN
            and s._config.port == 5900
            and not getattr(s, "_relay_link", None)
            and os.getenv("ISS_MINI_DESKTOP") == "1"
        )

    def prewarm(s):
        if not eligible(s) or getattr(s, "_relay_jobs", None):
            return
        stage("starting SSH")
        jobs = s._relay_jobs = {}
        pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="iss-ssh")
        try:
            jobs[5900] = pool.submit(_open_master)
            if (STATE / "startup-assist.enabled").is_file():
                jobs[5901] = pool.submit(_open_master)
        except BaseException:
            _discard_pending(s)
            raise
        finally:
            pool.shutdown(wait=False)

    def begin(s):
        if not eligible(s):
            _discard_pending(s)
            return connect(s)
        try:
            if not getattr(s, "_relay_jobs", None):
                stage("starting SSH")
            link = s._relay_link = _take_master(s, 5900)
            stage("SSH established")
            s._share_sock = link.sock
            s._relay_video = None

            def relay_socket(addr, port):
                if port == 5901 and (STATE / "startup-assist.enabled").is_file():
                    from startup_stream import BurstVideo
                    # A negotiation retry can rebind media. Keep the master
                    # with this session and replace only its channels.
                    if s._relay_video is None:
                        s._relay_video = _take_master(s, port)
                    return BurstVideo(link, port, s._relay_video)
                return Media(link, port)

            s._bind_udp = relay_socket
            proxy = Connections(link)
            negotiation.socket = rfb.socket = proxy
            stats["reliable"] = True
            result = connect(s)
            _discard_pending(s)
            # This estimator and its transit samples belong to this session only.
            if s._rctl is not None:
                s._rctl.estimator.transit = getattr(s._sock_video, "transit", None)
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
            _discard_pending(s)
            link = getattr(s, "_relay_link", None)
            if link:
                negotiation.socket = rfb.socket = socket
                s._bind_udp = bind
                s._share_sock = None
                s._relay_link = None
                try:
                    if getattr(s, "_relay_video", None):
                        s._relay_video.close()
                finally:
                    s._relay_video = None
                    link.close()

    Session._prewarm_relay = prewarm
    Session.connect = begin
    Session.close = finish
