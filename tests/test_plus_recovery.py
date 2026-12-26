"""Deterministic Plus transport and bitrate tests without a remote connection."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import socket
import threading
import pytest


@pytest.fixture
def modules(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "plus"))
    import recovery
    import startup_stream

    return recovery, startup_stream


def test_transit_measures_excess_only_and_expires_idle_samples(modules):
    delay = modules[0].TransitDelay()
    for tick in range(2001):
        now = tick * 0.001
        delay.observe(now + 86400 - 0.025, now)
    assert delay.sample[1] == pytest.approx(0, abs=1e-8)
    assert len(delay._minima) <= 21
    for now in (2.2, 2.3, 2.41):
        delay.observe(now + 86400 - 0.155, now)
    assert delay.sample == pytest.approx((2.41, 0.13, 0.21))
    delay.observe(86400 + 50, 51)
    assert delay.sample == (51, 0, 0)


def test_paused_peer_clock_rebases_without_waiting_for_minimum_to_expire(modules):
    delay = modules[0].TransitDelay()
    delay.observe(1000, 0)
    for i in range(12):
        # Five seconds passed here, but only 50 ms on the sleeping peer.
        delay.observe(1000.05 + i * 0.05, 5 + i * 0.05)
        assert delay.sample[1:] == pytest.approx((0, 0))
    assert delay.peak == pytest.approx(0)
    for i in range(8):
        delay.observe(1000.65 + i * 0.05, 5.75 + i * 0.05)
    assert delay.sample[1:] == pytest.approx((0.15, 0.35))


def test_real_transit_lag_survives_long_stall_and_buffered_replay(modules):
    delay = modules[0].TransitDelay()
    delay.observe(1000, 0)
    delay.observe(1000.05, 5)
    # The sender did not sleep. A backlog arrives in a burst and drains.
    delay.observe(1000.55, 5.01)
    assert delay.sample[1] == pytest.approx(4.46)
    for i in range(100):
        delay.observe(1003 + i * 0.05, 5.05 + i * 0.05)
    assert delay.sample[1] == pytest.approx(2.05)
    assert delay.sample[2] > 4
    # A long pause advancing both clocks equally must not erase existing lag.
    delay.observe(1013, 15.05)
    assert delay.sample[1] == pytest.approx(2.05)


def test_split_fragmentation_reordering_and_duplicate_replay(modules):
    stream = modules[1]
    header = stream.BLOCK
    primary, peer = socket.socketpair()
    side, helper = socket.socketpair()
    finished = threading.Event()
    with primary, peer, side, helper:
        primary.settimeout(1)
        ordered = stream.Ordered(primary, side, threading.Lock(), finished.set)
        a = header.pack(1, 3, 10.0) + b"one"
        b = header.pack(2, 3, 10.1) + b"two"
        for byte in b:
            ordered.consume(1, bytes([byte]))
        ordered.consume(0, a + b)
        assert ordered.recv(1024) == b"onetwo"
        assert ordered.waiting == 0
        assert ordered.transit.sample[0] is not None
        ordered.consume(1, header.pack(0, 0, 0))
        assert finished.wait(1)
        peer.sendall(header.pack(3, 5, 10.2) + b"three")
        assert ordered.recv(1024) == b"three"
        ordered.close()


def simulate(est, start, ticks, kbps, *, lag=0, backlog=0):
    for i in range(start, start + ticks):
        now = i / 20
        est.transit.observe(now - lag - 0.012, now)
        est.update(now, int(kbps * 0.05 * 125), 90, 90, backlog)
    return est.bwe_kbps


def test_startup_conservative_then_normal_even_without_lock_info(modules):
    recovery, _ = modules
    est = recovery.PairedEstimator()
    est.transit = recovery.TransitDelay()
    assert simulate(est, 0, 60, 65_000) == 20_000
    assert 20_000 < simulate(est, 60, 40, 500) < 50_000
    assert simulate(est, 100, 80, 500) == 50_000
    assert simulate(est, 180, 240, 65_000) == 65_000


def test_repeated_lock_notifications_and_wake_do_not_restart_ramp(modules):
    recovery, _ = modules
    est = recovery.PairedEstimator()
    est.transit = recovery.TransitDelay()
    assert simulate(est, 0, 180, 500) == 50_000
    with ThreadPoolExecutor(max_workers=1) as ui:
        ui.submit(est.set_locked, True).result()
        assert simulate(est, 180, 1, 65_000) == 20_000
        for tick in range(181, 300):
            est.set_locked(True)
            assert simulate(est, tick, 1, 65_000) == 20_000
        ui.submit(est.set_locked, False).result()
        for tick in range(300, 420):
            est.set_locked(False)
            simulate(est, tick, 1, 500)
        assert est.bwe_kbps == 50_000

        ui.submit(est.resume).result()
        assert simulate(est, 420, 20, 500) == 20_000
        midway = simulate(est, 440, 40, 500)
        assert 20_000 < midway < 50_000
        ui.submit(est.resume).result()  # display wakes after the system
        assert simulate(est, 480, 1, 500) > midway
        assert simulate(est, 481, 79, 500) == 50_000
    assert est.decreases == 0


def test_congestion_can_lower_locked_and_waking_budget(modules):
    recovery, _ = modules
    est = recovery.PairedEstimator()
    est.transit = recovery.TransitDelay()
    est.set_locked(True)
    simulate(est, 0, 70, 15_000)
    assert simulate(est, 70, 20, 15_000, lag=0.3) == 18_000
    assert est.decreases > 0
    est.resume()
    assert simulate(est, 90, 30, 15_000, lag=0.3) == 18_000
    est.set_locked(False)
    assert simulate(est, 120, 40, 15_000, lag=0.3) == 18_000
    assert simulate(est, 160, 160, 500) == 50_000


def test_real_delay_reduces_target_with_empty_local_queue_then_recovers(modules):
    recovery, _ = modules
    est = recovery.PairedEstimator()
    est.transit = recovery.TransitDelay()
    assert simulate(est, 0, 180, 25_000) == 50_000
    assert simulate(est, 180, 3, 25_000, lag=0.15) == 50_000
    assert simulate(est, 183, 10, 25_000) == 50_000
    assert simulate(est, 193, 12, 25_000, lag=0.12) == 30_000
    assert est.decreases == 1
    assert simulate(est, 205, 80, 15_000, lag=0.12) == 18_000
    assert simulate(est, 285, 360, 1000) == 50_000
    assert simulate(est, 645, 600, 65_000) == 65_000


def test_idle_and_short_bursts_do_not_force_a_cut(modules):
    recovery, _ = modules
    est = recovery.PairedEstimator()
    est.transit = recovery.TransitDelay()
    simulate(est, 0, 180, 500)
    assert simulate(est, 180, 40, 500, lag=0.18) == 50_000
    assert simulate(est, 220, 2, 10_000, backlog=450) == 50_000
    assert simulate(est, 222, 1, 10_000) == 50_000
    assert simulate(est, 223, 10, 10_000, backlog=500) < 50_000


def test_default_rate_controller_is_unchanged_when_plus_is_not_installed(
    modules, monkeypatch
):
    recovery, _ = modules
    rate = recovery.rate_control
    native = rate.BandwidthEstimator
    assert rate.RateControl().estimator.config.floor_kbps == 4000
    monkeypatch.setattr(rate, "BandwidthEstimator", native)
    recovery.install()
    rctl = rate.RateControl()
    assert rctl.estimator.bwe_kbps == 20_000
    assert rctl.estimator.config.initial_kbps == 50_000
    assert rctl.estimator.config.floor_kbps == 18_000
    for i in range(230):
        rctl.note_packet(1, i, i * 4500, 800, i / 20)
        rctl.tick(2, i / 20, backlog=520 if i >= 25 else 0)
    assert 18_000 <= rctl.last_bwe < 50_000
