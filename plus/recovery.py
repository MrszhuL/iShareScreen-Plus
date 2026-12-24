"""Preserve initial video budget during startup in the paired viewer.

Keep the 50 to 65 Mbps range. Wait for sustainable delivery before probing
above the initial budget. Idle desktops need no filler traffic.
"""

from dataclasses import replace
from isharescreen.proxy import rate_control


class PairedEstimator(rate_control.BandwidthEstimator):
    def __init__(self, config=None):
        cfg = config or rate_control.EstimatorConfig()
        super().__init__(replace(cfg, floor_kbps=cfg.initial_kbps))
        self._observing_startup = True
        self._normal_ratio = cfg.app_limited_ratio
        # During the first burst, receiving 30 of the requested 50 Mbps
        # can indicate a saturated relay. Do not ask for even more on
        # that evidence. Keep all real bytes and loss in the estimator.
        self.config = replace(self.config, app_limited_ratio=0.96)

    def update(self, now, rx_bytes, expected, received, backlog=0):
        if (
            self._observing_startup
            and self._start is not None
            and now - self._start >= 25
            and backlog < self.config.backlog_low
        ):
            self.config = replace(self.config, app_limited_ratio=self._normal_ratio)
            self._observing_startup = False
        return super().update(now, rx_bytes, expected, received, backlog)


def install():
    rate_control.BandwidthEstimator = PairedEstimator
