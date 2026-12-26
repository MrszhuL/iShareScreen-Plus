"""Explicit per-session microphone forwarding. No capture or connection on import."""

from collections import deque
from contextlib import contextmanager
from pathlib import Path
import ctypes
import os
import select
import subprocess
import threading
import time

from transport import DEST, SSH, Link


class VoiceError(Exception):
    pass


class RenderFeedback:
    """Only a device render callback can confirm playback, even for silence."""

    def __init__(self, proc, notify):
        self.fd = proc.stdout.fileno()
        self.notify = notify
        self.pending = b""
        self.last = time.monotonic()
        self.state = None

    def poll(self):
        now = time.monotonic()
        if select.select([self.fd], [], [], 0)[0]:
            chunk = os.read(self.fd, 256)
            if not chunk:
                raise VoiceError("远端麦克风通道已断开")
            *lines, self.pending = (self.pending + chunk).split(b"\n")
            if len(self.pending) > 5 or any(s not in (b"PLAY", b"QUIET") for s in lines):
                raise VoiceError("BlackHole 2ch 返回了无效的状态")
            if lines:
                self.last = now
                state = "live" if lines[-1] == b"PLAY" else "quiet"
                if state != self.state:
                    self.state = state
                    self.notify(state, None)
        if now - self.last > 4:
            raise VoiceError("BlackHole 2ch 未确认收到声音，共享已关闭")


def permission(prompt):
    from native_display import lib
    check = lib.iss_microphone_permission
    check.argtypes = [ctypes.c_int]
    check.restype = ctypes.c_int
    return check(int(prompt))


def receiver(sock):
    # Only use the already authenticated connection for this session.
    if not sock:
        raise VoiceError("同步通道未连接，请稍后再试")
    link = Link(existing=sock)
    link.open_master()
    # Long remote command lines can overflow the macOS SSH multiplexer's
    # socket before it can pass the session FDs. Send the source on stdin
    # instead. No PCM is sent until the receiver answers READY.
    script = Path(__file__).with_name("MicrophonePeer.swift").read_bytes()
    command = (f'src=$(/bin/dd bs=1 count={len(script)} 2>/dev/null) && '
               'exec /usr/bin/swift -e "$src"')
    proc = subprocess.Popen(
        [*SSH, *link.opts, DEST, command],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        bufsize=0,
    )
    try:
        if proc.stdin.write(script) != len(script):
            raise BrokenPipeError
    except OSError as exc:
        proc.stdin.close()
        proc.stdout.close()
        proc.terminate()
        proc.wait()
        raise VoiceError("未能启动远端麦克风通道，请检查连接") from exc
    return proc


def wait_ready(proc, cancel):
    limit = time.monotonic() + 45
    answer = b""
    while not cancel.is_set() and time.monotonic() < limit:
        if not select.select([proc.stdout], [], [], 0.1)[0]:
            continue
        chunk = os.read(proc.stdout.fileno(), 64)
        if not chunk:
            break
        answer += chunk
        routes = {b"READY\n": "direct", b"ISOLATED\n": "private", b"GUARDED\n": "guarded"}
        if answer in routes:
            proc.blackhole_route = routes[answer]
            return True
        if answer == b"NO_DEVICE\n":
            raise VoiceError("请在远端安装 BlackHole 2ch，并检查音频输入设备")
        if b"\n" in answer or len(answer) > 32:
            break
    if cancel.is_set():
        return False
    raise VoiceError("远端麦克风通道不可用，请检查 BlackHole 2ch")


@contextmanager
def microphone(callback):
    import sounddevice as sd

    stream = sd.RawInputStream(
        samplerate=24000, channels=1, dtype="int16", blocksize=480,
        latency="low", callback=callback,
        extra_settings=sd.CoreAudioSettings(change_device_parameters=False),
    )
    started = False
    try:
        stream.start()
        started = True
        yield stream
    finally:
        try:
            if started:
                stream.stop()
        finally:
            stream.close()


class Voice:
    """One start, one stop. Neither a reconnect nor a wake reuses consent."""

    def __init__(self, sock, notify):
        self.cancel = threading.Event()
        self.sock = sock
        self.notify = notify
        self.thread = threading.Thread(target=self._run, name="iss-mic", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.cancel.set()

    def _run(self):
        error = None
        proc = None
        try:
            proc = receiver(self.sock)
            if not wait_ready(proc, self.cancel) or self.cancel.is_set():
                return
            self.route = proc.blackhole_route
            auth = permission(True)
            if not auth:
                self.notify("permission", None)
            deadline = time.monotonic() + 80
            while not auth and time.monotonic() < deadline:
                if self.cancel.wait(0.15) or proc.poll() is not None:
                    return
                auth = permission(False)
            if auth != 1:
                raise VoiceError("请在系统设置的「麦克风」里允许 iShareScreen Plus")
            if not self.cancel.is_set() and proc.poll() is None:
                self._stream(proc)
        except VoiceError as exc:
            error = str(exc)
        except Exception:
            error = "麦克风共享中断，请检查本机输入设备和远程连接"
        finally:
            if proc is not None:
                proc.stdin.close()
                proc.stdout.close()
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    try:
                        proc.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
            self.notify("off", None if self.cancel.is_set() else error)

    def _stream(self, proc):
        blocks = deque(maxlen=4)
        ready = threading.Event()

        def capture(data, frames, clock, status):
            if not self.cancel.is_set():
                blocks.append((time.monotonic(), bytes(data)))
                ready.set()

        fd = proc.stdin.fileno()
        os.set_blocking(fd, False)
        with microphone(capture) as stream:
            if self.cancel.is_set():
                return
            self.notify("sending", None)
            feedback = RenderFeedback(proc, self.notify)
            last = time.monotonic()
            while not self.cancel.is_set():
                if proc.poll() is not None or not stream.active:
                    raise VoiceError("麦克风或远端音频设备已断开")
                feedback.poll()
                if time.monotonic() - last > 2:
                    raise VoiceError("麦克风数据超时，共享已关闭")
                if not blocks:
                    ready.wait(0.05)
                    ready.clear()
                    continue
                stamp, data = blocks.popleft()
                if time.monotonic() - stamp > 0.10:
                    continue
                # One 20 ms packet at a time. Never block the input callback.
                while data and not self.cancel.is_set():
                    if not select.select([], [fd], [], 0.1)[1]:
                        raise VoiceError("麦克风传输阻塞，共享已关闭")
                    written = os.write(fd, data)
                    if written <= 0:
                        raise BrokenPipeError
                    data = data[written:]
                last = time.monotonic()
