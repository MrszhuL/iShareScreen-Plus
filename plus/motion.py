"""Pace native vertical trackpad deltas for the paired desktop's wheel channel.

The transport accepts only whole-pixel presses. Keep subpixel displacement,
preserve the Mac's momentum events and never generate a second inertia tail.
Only the main thread touches AppKit. The worker enqueues to AsyncInputController.
"""

import math
import threading
import time

import AppKit as A
import scrolling

INTERVAL = 1 / 120
WEIGHTS = (0.375, 0.5, 0.125)
MAX_AGE = 0.034
# Counts for the optional, short-lived performance sampler. No positions or content.
counts = dict(precise=0, fallback=0, bursts=0, stale=0, capped=0,
              starts=0, reversals=0, immediate=0, immediate_reverse=0,
              local_enqueue_max_ms=0.0)


def distance(delta, level):
    """One smooth, odd transfer curve, independent of callback timing.

    Use native point displacement. A light movement stays nearly linear;
    large flicks approach the existing wire limit without a hard knee.
    """
    v = delta * 11.0
    return -(level / 100) * v / math.hypot(1.0, (v / 50) ** 2) ** 0.5


class Pulses:
    def __init__(self):
        self.clear()

    def clear(self):
        self.slots = [0.0, 0.0, 0.0]
        self.advance = 0.0
        self.fraction = 0.0
        self.last = None
        self.sample_time = None
        self.sign = 0
        self.level = None
        self.left = 0

    def add(self, delta, level, now, began=False, stamp=None, responsive=True):
        if not delta or not math.isfinite(delta):
            return
        sign = 1 if delta > 0 else -1
        if (
            began
            or sign != self.sign
            or self.level != level
            or self.last is None
            or (self.left and now - self.last > MAX_AGE)
            or now - self.last > 0.180
        ):
            self.clear()
        first = self.last is None
        self.last, self.sign, self.level = now, sign, level
        # A tiny move after a pause should stay tiny. Ease in using the
        # native event timestamp, never a gap caused by a busy renderer.
        # At 60 Hz and up only native displacement determines the result.
        gain = 1.0
        if stamp is not None:
            if self.sample_time is None:
                gain = 0.11
            elif stamp > self.sample_time:
                gain = min(1.0, max(0.11, (1 / 60) / (stamp - self.sample_time)))
        self.sample_time = stamp
        amount = distance(delta * gain, level)
        limit = level * 0.5
        direct = first and responsive and stamp is not None
        if direct:
            # Send up to half a native step right away. For a gentle start
            # this avoids rounding the first two substeps to zero. Keep
            # large flicks bounded, then repay the lead on this gesture only.
            mag = abs(amount)
            lead = max(mag * WEIGHTS[0], min(0.1 * limit, abs(distance(delta, level)) * 0.5))
            rest = max(0.0, mag - lead)
            self.advance = max(0.0, lead - mag)
            steps = (-sign * lead, -sign * rest * 0.8, -sign * rest * 0.2)
        else:
            if self.advance > 0:
                repay = min(self.advance, abs(amount) * 0.25)
                amount += sign * repay
                self.advance -= repay
            steps = tuple(weight * amount for weight in WEIGHTS)
        for i, step in enumerate(steps):
            wanted = self.slots[i] + step
            if abs(wanted) > limit:
                counts["capped"] += 1
            self.slots[i] = min(limit, max(-limit, wanted))
        self.left = len(WEIGHTS)
        return direct

    def take(self, now):
        if not self.left:
            return 0
        if now - self.last > MAX_AGE:
            counts["stale"] += 1
            self.clear()
            return 0
        self.left -= 1
        total = self.fraction + self.slots.pop(0)
        self.slots.append(0.0)
        ticks = round(total)
        self.fraction = total - ticks
        return ticks


class Trackpad:
    def __init__(self, owner):
        self.owner = owner
        self.cv = threading.Condition()
        self.pulses = Pulses()
        self.position = None
        self.deadline = 0.0
        self.closed = False
        self.thread = threading.Thread(
            target=self.run, name="iss-trackpad", daemon=True
        )
        self.thread.start()

    def handle(self, cursor, dy):
        """Return True only when this object owns the vertical component."""
        if (
            not dy
            or cursor is None
            or not self.owner.smooth
            or not self.owner.focus
            or self.owner.blocked
        ):
            return False
        began = False
        stamp = None
        try:
            event = self.owner.app.currentEvent()
            if event is None or event.type() != A.NSEventTypeScrollWheel:
                raise ValueError("no current wheel event")
            if not event.hasPreciseScrollingDeltas():
                self.cancel()
                return False
            phase = event.phase()
            if (phase | event.momentumPhase()) & A.NSEventPhaseCancelled:
                self.cancel()
                return True
            began = bool(phase & A.NSEventPhaseBegan)
            delta = float(event.scrollingDeltaY())
            if not math.isfinite(delta) or dy * delta <= 0:
                raise ValueError("unmatched delta")
            stamp = float(event.timestamp())
            counts["precise"] += 1
        except Exception:
            # Some GLFW builds dispatch after AppKit has cleared currentEvent.
            delta = dy * 10.0
            counts["fallback"] += 1
        with self.cv:
            if self.closed:
                return False
            self.position = cursor
            now = time.monotonic()
            reverse = self.pulses.sign * delta < 0
            direct = self.pulses.add(
                delta, scrolling.vertical.level, now, began, stamp,
                getattr(self.owner, "responsive", True),
            )
            if direct:
                # The session has a separate ordered socket writer. Place the
                # first step on its queue now, even if the old direction's
                # next substep was still waiting on the timer.
                counts["starts"] += 1
                counts["reversals"] += int(reverse)
                self.deadline = now + INTERVAL
                if self.send_step(now):
                    counts["immediate"] += 1
                    counts["immediate_reverse"] += int(reverse)
                    counts["local_enqueue_max_ms"] = max(
                        counts["local_enqueue_max_ms"], round((time.monotonic() - now) * 1000, 3)
                    )
            self.cv.notify()
        return True

    def cancel(self):
        with self.cv:
            self.pulses.clear()
            self.position = None
            self.cv.notify()

    def move(self, cursor):
        with self.cv:
            if cursor is None:
                self.pulses.clear()
            self.position = cursor

    def send_step(self, now):
        # Called under self.cv by both the native callback and pacing worker.
        ticks = self.pulses.take(now)
        if not ticks or self.position is None:
            return False
        if not self.owner.focus or self.owner.blocked:
            self.pulses.clear()
            return False
        try:
            self.owner.session.input.scroll_event(*self.position, 0, ticks)
            counts["bursts"] += 1
            return True
        except Exception:
            self.pulses.clear()
            return False

    def run(self):
        with self.cv:
            while not self.closed:
                if not self.pulses.left:
                    self.cv.wait()
                    continue
                now = time.monotonic()
                if now < self.deadline:
                    self.cv.wait(self.deadline - now)
                    continue
                # Never replay a burst of delayed pulses to catch up.
                self.deadline = (
                    max(now + INTERVAL * 0.85, self.deadline + INTERVAL)
                    if now - self.deadline < INTERVAL
                    else now + INTERVAL
                )
                self.send_step(now)

    def close(self):
        with self.cv:
            self.closed = True
            self.pulses.clear()
            self.position = None
            self.cv.notify()
        self.thread.join(timeout=0.25)
