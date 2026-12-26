"""SSH startup tests use a gated fake master and local socket pairs only."""

import threading
from pathlib import Path
from queue import Queue
from types import SimpleNamespace

import pytest


@pytest.fixture
def relay_session(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "plus"))
    import relay
    import startup_stream as stream
    from isharescreen.proxy import session

    enabled = tmp_path / "reliable.enabled"
    enabled.touch()
    env = SimpleNamespace(
        opened=Queue(), closed=Queue(), gate=threading.Event(), calls=[],
        assist=tmp_path / "startup-assist.enabled", fail=None,
    )
    env.assist.touch()
    peers = []

    class Master:
        def __init__(self):
            self.opts = [str(id(self))]
            self.sock = self.opts[0]

        def open_master(self):
            env.opened.put(self)
            assert env.gate.wait(5)
            if env.fail == "master":
                raise ConnectionError("master")

        def close(self):
            env.closed.put(self)

    def launch(cmd, *, stdin, stdout, stderr):
        role = cmd[-1].split()[-2]
        env.calls.append((role, cmd[-3]))
        peers.append(stdin.dup())
        stdin.sendall(b"BAD-PIPE\n" if env.fail == role else relay.READY)
        return SimpleNamespace(poll=lambda: 0)

    class Session:
        _config = SimpleNamespace(host="paired.invalid", username="test", port=5900)
        _rctl = _sock_video = None

        @staticmethod
        def _bind_udp(addr, port):
            return None

        def connect(self):
            if env.fail == "connect":
                raise ConnectionError("connect")
            self._sock_video = self._bind_udp("", 5901)

        def close(self):
            if self._sock_video:
                self._sock_video.close()
                self._sock_video = None

    monkeypatch.setenv("ISS_MINI_DESKTOP", "1")
    monkeypatch.setattr(session, "Session", Session)
    monkeypatch.setattr(relay, "HOST", Session._config.host)
    monkeypatch.setattr(relay, "LOGIN", Session._config.username)
    monkeypatch.setattr(relay, "STATE", tmp_path)
    monkeypatch.setattr(relay, "ENABLED", enabled)
    monkeypatch.setattr(relay, "stage", lambda _: None)
    monkeypatch.setattr(relay, "stats", {})
    monkeypatch.setattr(stream, "stats", {})
    monkeypatch.setattr(relay, "Link", Master)
    monkeypatch.setattr(stream, "Link", Master)
    monkeypatch.setattr(stream, "peer_call", lambda role, path: role)
    monkeypatch.setattr(relay, "subprocess", SimpleNamespace(Popen=launch, DEVNULL=-3))
    relay.install()
    env.session = Session()
    try:
        yield env
    finally:
        env.gate.set()
        env.session.close()
        for peer in peers:
            peer.close()


def take_two(queue):
    return {queue.get(timeout=2), queue.get(timeout=2)}


def test_prewarm_overlaps_main_thread_and_reuses_both_masters(relay_session):
    env = relay_session
    s = env.session
    s._prewarm_relay()
    s._prewarm_relay()
    # Both SSH jobs must start before the main thread finishes renderer setup.
    masters = take_two(env.opened)
    assert len(masters) == 2
    env.gate.set()
    s.connect()
    s._prewarm_relay()
    s._sock_video.io.retire()
    s._sock_video.close()
    assert env.closed.empty()
    s._sock_video = s._bind_udp("", 5901)
    assert env.opened.empty()
    assert env.calls == [("assist", s._share_sock), ("primary", s._relay_video.sock)] * 2
    assert {s._relay_link, s._relay_video} == masters
    s.close()
    s.close()
    assert take_two(env.closed) == masters and env.closed.empty()
    # Cold reconnects keep the old public Session API.
    s.connect()
    fresh = take_two(env.opened)
    assert not fresh.intersection(masters)
    s.close()
    assert take_two(env.closed) == fresh


def test_close_before_ready_disposes_late_results(relay_session):
    env = relay_session
    env.session._prewarm_relay()
    masters = take_two(env.opened)
    env.session.close()
    assert env.closed.empty()
    env.gate.set()
    assert take_two(env.closed) == masters
    assert env.closed.empty() and not env.calls


@pytest.mark.parametrize("failure", ["master", "connect", "assist", "primary"])
def test_startup_failure_releases_both_masters(relay_session, failure):
    env = relay_session
    env.fail = failure
    env.session._prewarm_relay()
    masters = take_two(env.opened)
    env.gate.set()
    with pytest.raises(ConnectionError):
        env.session.connect()
    env.session.close()
    assert take_two(env.closed) == masters
    assert env.opened.empty() and env.closed.empty()


@pytest.mark.parametrize("toggle_after_start", [False, True])
def test_single_stream_does_not_keep_an_extra_master(relay_session, toggle_after_start):
    env = relay_session
    if not toggle_after_start:
        env.assist.unlink()
    env.session._prewarm_relay()
    masters = {env.opened.get(timeout=2)}
    if toggle_after_start:
        masters.add(env.opened.get(timeout=2))
        env.assist.unlink()
    env.gate.set()
    env.session.connect()
    control = env.session._relay_link
    if toggle_after_start:
        assert env.closed.get(timeout=2) in masters - {control}
    assert env.opened.empty() and env.closed.empty()
    env.session.close()
    assert env.closed.get(timeout=2) is control


@pytest.mark.parametrize("key", ["host", "username", "port", "desktop"])
def test_only_paired_desktop_can_prewarm(relay_session, monkeypatch, key):
    env = relay_session
    if key == "desktop":
        monkeypatch.delenv("ISS_MINI_DESKTOP")
    else:
        setattr(env.session._config, key, None)
    env.session._prewarm_relay()
    env.session.connect()
    assert env.opened.empty() and not env.calls
