"""Bounded recovery for a viewer that has stopped receiving decoded frames."""


class ScreenRecovery:
    """Main-thread state. All times and frame stamps use the local monotonic clock."""

    def __init__(self):
        self.locked = None
        self._frame = None
        self._deadline = None
        self._attempts = 0
        self._returning = False
        self._operated = False
        self._focused = False
        self._last_request = float("-inf")
        self._last_wake = float("-inf")
        self._last_auto = float("-inf")
        self._tried = False

    def _cancel(self):
        self._deadline = None
        self._attempts = 0
        self._operated = False

    def tick(self, now, frame, *, focused, locked, wake=False, activity=False,
             manual=False, busy=False):
        """Return a single action or None. Static content alone never arms recovery."""
        entered = focused and not self._focused
        self._focused = focused
        unlocked = self.locked is True and locked is False
        self.locked = locked
        if frame != self._frame:
            self._frame = frame
            self._tried = False
            self._returning = False
            self._cancel()
        if wake and now - self._last_wake >= 10:
            self._last_wake = now
            self._returning = True
            self._cancel()
        if unlocked:
            self._returning = True
        if not focused and not manual:
            self._cancel()
            return
        if not frame:
            return  # The initial burst has its own recovery protocol.
        if manual:
            self._cancel()
            self._deadline = now
        if activity and not self._operated and self._attempts >= 2:
            # The window may have woken a long time before the user returned.
            # Give actual interaction its own chance to restore the stream.
            self._cancel()
        if self._deadline is None:
            # Give the normal input response a chance to arrive first. Even
            # healthy desktops can go quiet indefinitely on a static image.
            if self._returning or ((entered or activity) and now - frame >= 5):
                self._deadline = now + 0.45
            else:
                return
        if activity:
            self._operated = True
        if now < self._deadline:
            return
        if self._attempts < 2:
            if now - self._last_request < 1.5:
                return
            self._attempts += 1
            self._last_request = now
            self._deadline = now + (1.8 if self._attempts == 1 else 4)
            return "refresh"
        if not self._operated or not (self._returning or locked):
            return
        if busy:
            # Don't surprise the user after a long transfer. Require fresh input.
            self._operated = False
            return
        if not self._tried and now - self._last_auto >= 60:
            self._tried = True
            self._last_auto = now
            self._returning = False
            self._deadline = None
            self._operated = False
            return "recover"


def request_refresh(session):
    # The existing TX path coalesces requests, sends an all-tile FIR even
    # when idle, and serializes it with the rest of the control traffic.
    session._needs_post_layout_fir = True
    session._tx_wakeup.set()
