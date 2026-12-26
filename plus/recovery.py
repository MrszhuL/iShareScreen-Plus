"""Adapt the paired viewer's video target to persistent transport or decode lag."""

from collections import deque
from dataclasses import replace
from threading import Lock

from isharescreen.proxy import rate_control


class TransitDelay:
    """Estimate extra time in the SSH path without synchronizing the Macs' clocks.

    Compare elapsed time with the best delivery in the last 30 seconds. Measure
    when a block becomes playable, including waits for earlier blocks. Publish
    one immutable sample to the separate rate-control thread.
    """

    def __init__(self):
        self._minima = deque()
        self._since = None
        self._last_sent = None
        self._clock_jump = None
        self.peak = 0.0
        self.sample = (None, 0.0, 0.0)

    def observe(self, sent, now):
        elapsed = now - sent
        # Use 100 ms buckets to bound storage even during a large keyframe.
        bucket = int(now * 10)
        minima = self._minima
        previous = self.sample[0]
        if previous is not None and now - previous >= 3:
            # A sleeping peer's monotonic clock can pause while ours runs.
            # A local sleep decreases elapsed, so the normal minimum handles it.
            if now - previous - (sent - self._last_sent) >= 2:
                self._clock_jump = (now, elapsed)
        self._last_sent = sent
        if self._clock_jump is not None:
            start, offset = self._clock_jump
            self._since = None
            if elapsed < offset - 0.2:
                # A burst of queued SSH data is catching up. Keep the old baseline.
                self._clock_jump = None
            elif now - start < 0.3:
                self.sample = (now, 0.0, 0.0)
                return
            else:
                minima.clear()
                minima.append((bucket, offset))
                self._clock_jump = None
        while minima and minima[0][0] <= bucket - 300:
            minima.popleft()
        while minima and minima[-1][1] >= elapsed:
            minima.pop()
        if not minima or bucket > minima[-1][0]:
            minima.append((bucket, elapsed))
        extra = elapsed - minima[0][1]
        self.peak = max(self.peak, extra)
        if extra < 0.080:
            self._since = None
        elif self._since is None or previous is None or now - previous > 0.25:
            self._since = now
        duration = 0.0 if self._since is None else now - self._since
        self.sample = (now, extra, duration)


class PairedEstimator(rate_control.BandwidthEstimator):
    def __init__(self, config=None):
        cfg = config or rate_control.EstimatorConfig()
        floor = min(cfg.initial_kbps, cfg.ceiling_kbps, max(18_000, cfg.floor_kbps))
        super().__init__(replace(cfg, floor_kbps=floor, app_limited_ratio=0.96))
        self._normal_ratio = cfg.app_limited_ratio
        self.transit = None
        self._busy_since = None
        self._normal_target = self.estimate_kbps
        self._quiet_cap = min(self._normal_target, max(floor, 20_000))
        self.estimate_kbps = self._quiet_cap
        self._warming = True
        self._signals = Lock()
        self._locked = False
        self._wake_pending = False
        self._last_wake = None

    def set_locked(self, locked: bool) -> None:
        """Publish remote lock state. Only the feedback thread adjusts rates."""
        with self._signals:
            self._locked = locked

    def resume(self) -> None:
        """Notify the feedback thread of a system or display wake."""
        with self._signals:
            self._wake_pending = True

    def _quiet_reason(self, now):
        with self._signals:
            locked = self._locked
            wake, self._wake_pending = self._wake_pending, False
        # The system and display can wake several seconds apart. Treat this
        # as one transition and keep the original congestion history.
        if wake and (self._last_wake is None or now - self._last_wake >= 10):
            self._last_wake = now
        if locked:
            return "locked"
        if self._start is None or now - self._start < 3:
            return "startup"
        if self._last_wake is not None and now - self._last_wake < 1:
            return "wake"
        return None

    def update(self, now, rx_bytes, expected, received, backlog=0):
        c = self.config
        if (
            self._start is not None
            and now - self._start >= 25
            and backlog < c.backlog_low
            and c.app_limited_ratio != self._normal_ratio
        ):
            self.config = c = replace(c, app_limited_ratio=self._normal_ratio)

        quiet = self._quiet_reason(now)
        if quiet:
            self._warming = True
            self.estimate_kbps = min(self.estimate_kbps, self._quiet_cap)
        previous = self.estimate_kbps
        super().update(now, rx_bytes, expected, received, backlog)
        # This is a ceiling, not a pinned rate. The ordinary loss and
        # backlog logic can still lower it, including while locked.
        if quiet:
            self.estimate_kbps = min(self.estimate_kbps, self._quiet_cap)
            if self.state != "decrease":
                self.state = quiet
        if now - self._start < c.startup_grace_s:
            return self.bwe_kbps

        # A reliable SSH connection can be far behind while the local decode
        # queue is empty. A single slow packet or a static screen is not a
        # congestion signal. Do not cut twice for the same backlog/loss event.
        delayed = False
        if self.transit is not None:
            last, extra, duration = self.transit.sample
            delayed = (
                last is not None
                and now - last <= 0.15
                and extra >= 0.080
                and duration >= 0.20
                and (self.receive_kbps or 0) >= 4_000
            )
        if backlog < c.backlog_low:
            self._busy_since = None
        elif self._busy_since is None:
            self._busy_since = now
        queued = self._busy_since is not None and now - self._busy_since >= 0.20
        if delayed or queued:
            self.estimate_kbps = min(previous, self.estimate_kbps)
            if self._last_decrease is None or now - self._last_decrease >= 1.0:
                self._decrease(now)
                self.state = "ssh-delay" if delayed else "decode-backlog"
        elif (
            not quiet
            and self.estimate_kbps < self._normal_target
            and (
                self._last_decrease is None
                or now - self._last_decrease >= (1 if self._warming else 4)
            )
            and backlog < c.backlog_low
            and self.lossy_buckets < c.sustained_loss_buckets
            and (self.loss_fraction or 0) < c.increase_below_loss
        ):
            # Restore the normal budget even after movement stops. Bound each
            # step so waking from a stalled feedback thread cannot cause a jump.
            dt = min(self._window[-1][1], 0.1)
            step = (6000 if self._warming else 3000) * dt
            self.estimate_kbps = min(
                self._normal_target, max(self.estimate_kbps, previous + step)
            )
            if self._warming:
                self.state = "warmup"
        if not quiet and self.estimate_kbps >= self._normal_target:
            self._warming = False
        return self.bwe_kbps


def install():
    rate_control.BandwidthEstimator = PairedEstimator
