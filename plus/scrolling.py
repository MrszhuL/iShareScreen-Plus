"""Scale only the remote vertical wheel output, after GLFW's per-event cap."""

import os
from pathlib import Path

LEVELS = (50, 60, 70, 75, 80, 85, 90, 95, 100)
PREF = Path.home() / "Library/Application Support/iShareScreen Plus Open" / "vertical-percent.txt"


class Vertical:
    def __init__(self, level=80):
        self.level = level if level in LEVELS else 80
        self.remainder = 0
        self.direction = 0
        self.base = None

    def set(self, level):
        if level not in LEVELS:
            raise ValueError("unknown speed")
        self.level = level
        self.direction = self.remainder = 0

    def ticks(self, accum, dx, dy, dt_ms):
        if self.level == 100:
            return self.base(accum, dx, dy, dt_ms)
        if dy:
            direction = 1 if dy > 0 else -1
            changed = self.direction and self.direction != direction
            # Never send old capped motion on a new/reversed gesture.
            if changed or (dt_ms > 140 and abs(accum[1]) >= 1):
                accum[1] = 0.0
                self.remainder = 0
            self.direction = direction
        x, y = self.base(accum, dx, dy, dt_ms)
        if not y:
            return x, y
        scaled = y * self.level + self.remainder
        # Keep sub-tick motion and apply the same ratio to saturated flicks.
        sent = (abs(scaled) + 50) // 100 * (1 if scaled > 0 else -1)
        self.remainder = scaled - 100 * sent
        return x, sent


def _load():
    try:
        return int(PREF.read_text().strip())
    except (OSError, ValueError):
        return 80


vertical = Vertical(_load())


def set_level(level):
    vertical.set(level)
    temp = PREF.with_suffix(f".{os.getpid()}.tmp")
    temp.write_text(str(level) + "\n")
    temp.replace(PREF)


def install():
    from isharescreen.frontend.desktop import app

    if vertical.base is None:
        vertical.base = app._scroll_ticks
        app._scroll_ticks = vertical.ticks
