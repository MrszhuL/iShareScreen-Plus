"""Local OpenSSH transport for one explicitly linked Mac. No credential storage."""

import json
import os
import shlex
import subprocess as sp
import tempfile
import time
import uuid
from pathlib import Path

BASE = Path(__file__).resolve().parent
HOST = os.environ.get("ISS_PLUS_HOST", "")
LOGIN = os.environ.get("ISS_PLUS_ACCOUNT", "")
DEST = LOGIN + "@" + HOST
SSH = [
    "/usr/bin/ssh",
    "-T",
    "-o",
    "StrictHostKeyChecking=yes",
    "-o",
    "UpdateHostKeys=no",
    "-o",
    "ForwardAgent=no",
    "-o",
    "ClearAllForwardings=yes",
    "-o",
    "ConnectTimeout=7",
    "-o",
    "ServerAliveInterval=15",
    "-o",
    "ServerAliveCountMax=2",
]


class Link:
    def __init__(self, existing=None):
        self.tmp = None
        self.sock = existing
        self.proc = None
        self.home = None

    def open_master(self):
        if not self.sock:
            self.tmp = tempfile.TemporaryDirectory(prefix="iss-", dir="/tmp")
            self.sock = self.tmp.name + "/cm"
            cmd = [
                *SSH, "-M", "-S", self.sock, "-fN",
                "-o", "ControlPersist=25s",
                "-o", "BatchMode=yes",
                "-o", "PreferredAuthentications=publickey",
                DEST,
            ]
            try:
                result = sp.run(cmd, stdin=sp.DEVNULL, stdout=sp.DEVNULL,
                                stderr=sp.DEVNULL, timeout=18)
                if result.returncode:
                    raise ConnectionError("SSH public-key authentication failed")
            except BaseException:
                self.tmp.cleanup()
                self.tmp = None
                raise
        self.opts = [
            "-o",
            "BatchMode=yes",
            "-o",
            "ControlPath=" + self.sock,
            "-o",
            "ProxyCommand=/usr/bin/false",
            "-o",
            "StrictHostKeyChecking=yes",
        ]

    def connect(self):
        self.open_master()
        src = (BASE / "Peer.swift").read_text()
        self.proc = sp.Popen(
            [*SSH, *self.opts, DEST, "/usr/bin/swift -e " + shlex.quote(src)],
            stdin=sp.PIPE,
            stdout=sp.PIPE,
            stderr=sp.DEVNULL,
        )
        intro = self.call(dict(hello=True, keyboard=True))
        self.home = intro["home"]
        if not isinstance(self.home, str) or not self.home.startswith("/") or ".." in Path(self.home).parts:
            raise ConnectionError("unexpected home")
        return intro

    def call(self, request):
        if not self.proc or self.proc.poll() is not None:
            raise ConnectionError("session closed")
        self.proc.stdin.write(
            json.dumps(request, separators=(",", ":")).encode() + b"\n"
        )
        self.proc.stdin.flush()
        line = self.proc.stdout.readline(72 * 1024 * 1024)
        if not line or not line.endswith(b"\n"):
            raise ConnectionError("session ended")
        return json.loads(line)

    def close(self):
        if self.proc:
            try:
                self.proc.stdin.close()
                self.proc.wait(timeout=2)
            except (OSError, sp.TimeoutExpired):
                self.proc.terminate()
            self.proc.stdout.close()
        if self.tmp:
            try:
                sp.run(
                    [*SSH, *self.opts, "-O", "exit", DEST],
                    stdin=sp.DEVNULL,
                    stdout=sp.DEVNULL,
                    stderr=sp.DEVNULL,
                    timeout=3,
                )
            except Exception:
                pass
            self.tmp.cleanup()

    @staticmethod
    def _path(path):
        path = str(path)
        if (
            not path.startswith("/")
            or any(ord(c) < 32 for c in path)
            or ".." in Path(path).parts
        ):
            raise ValueError("invalid path")
        return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'

    def transfer(self, paths, to_remote, *, local_base=None, remote_base=None):
        paths = [Path(x) for x in paths]
        if not paths or any(not p.name or not p.is_absolute() for p in paths):
            raise ValueError("no paths")
        if len({p.name.casefold() for p in paths}) != len(paths):
            raise ValueError("same names")
        batch = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
        lines = []
        if to_remote:
            root = Path(remote_base or self.home + "/Downloads/iShareScreen")
            target = root / batch
            lines.extend(["-mkdir " + self._path(root), "mkdir " + self._path(target)])
        else:
            target = Path(local_base or Path.home() / "Downloads/iShareScreen") / batch
            target.mkdir(parents=True, mode=0o700)
        for p in paths:
            if to_remote and (p.is_symlink() or not (p.is_file() or p.is_dir())):
                raise ValueError("link or special file")
            lines.append(
                ("put -R " if to_remote else "get -R ")
                + self._path(p)
                + " "
                + self._path(target / p.name)
            )
        code = sp.run(
            ["/usr/bin/sftp", "-q", "-b", "-", *self.opts, DEST],
            input=("\n".join(lines) + "\n").encode(),
            stdout=sp.DEVNULL,
            stderr=sp.DEVNULL,
        ).returncode
        if code:
            raise OSError("transfer failed")
        return [str(target / p.name) for p in paths]
