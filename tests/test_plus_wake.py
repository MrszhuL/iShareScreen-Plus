"""Exercise recovery timing without sleeping or locking a real Mac."""
from pathlib import Path

import pytest


@pytest.fixture
def tick(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "plus"))
    import wake

    state = wake.ScreenRecovery()

    def advance(now, frame=1, focused=True, locked=False, **kwargs):
        return state.tick(now, frame, focused=focused, locked=locked, **kwargs)

    assert advance(1) is None
    return advance


def test_idle_does_not_trigger_reconnect(tick):
    assert tick(90) is None
    assert tick(91, activity=True) is None
    assert tick(91.5) == "refresh"
    assert tick(93.4) == "refresh"
    assert all(tick(t, activity=True) is None for t in range(98, 200))


def test_real_frame_cancels_all_automatic_work(tick):
    assert tick(2, wake=True, activity=True) is None
    assert tick(2.5) == "refresh"
    for t in range(3, 20):
        assert tick(t, frame=3) is None


def test_late_or_duplicate_wake_and_frame_while_unfocused(tick):
    assert tick(3, wake=True, focused=False) is None
    assert tick(10, wake=True, focused=False) is None
    assert tick(12, frame=12, focused=False) is None
    assert tick(13, frame=12, activity=True) is None
    assert tick(15, frame=12) is None


@pytest.mark.parametrize("cause", ["wake", "locked", "unlock"])
def test_recover_once_after_two_refreshes_and_actual_input(tick, cause):
    if cause == "unlock":
        tick(1.5, locked=True)
    lock = cause == "locked"
    assert tick(30, wake=cause == "wake", locked=lock, activity=True) is None
    assert tick(30.4, locked=lock) is None
    assert tick(30.5, locked=lock) == "refresh"
    assert tick(32.2, locked=lock) is None
    assert tick(32.4, locked=lock) == "refresh"
    assert tick(36.3, locked=lock) is None
    assert tick(36.5, locked=lock) == "recover"
    assert all(tick(t, locked=lock, activity=True) != "recover" for t in range(37, 120))


def test_busy_file_transfer_requires_new_activity_after_completion(tick):
    tick(10, wake=True, activity=True)
    assert tick(10.5) == "refresh"
    assert tick(12.5) == "refresh"
    assert tick(17, busy=True, activity=True) is None
    assert tick(80) is None
    assert tick(81, activity=True) is None
    assert tick(81.5) == "refresh"
    assert tick(83.5) == "refresh"
    assert tick(88) == "recover"


def test_waking_without_activity_never_reconnects(tick):
    tick(10, wake=True)
    assert tick(11) == "refresh"
    assert tick(13) == "refresh"
    assert tick(20) is None
    assert tick(50, activity=True) is None
    assert tick(50.6, frame=50.5) is None


def test_blur_and_startup_suppress_recovery(tick):
    assert tick(2, wake=True, frame=None, activity=True) is None
    assert tick(4, frame=None) is None
    tick(15, locked=True, activity=True)
    assert tick(16, locked=True) == "refresh"
    assert tick(18, locked=True) == "refresh"
    assert tick(22, focused=False, locked=True) is None
    assert tick(25, locked=True) is None


def test_manual_refresh_is_rate_limited(tick):
    assert tick(1.1, manual=True) == "refresh"
    assert tick(1.2, manual=True) is None
    assert tick(1.4, frame=1.3) is None
    assert tick(8, frame=1.3) is None
