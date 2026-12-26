"""Forward keyboard shortcuts only while the paired remote view is key.

Mouse, scrolling, gestures and application switching via Spaces are outside
the tap mask. No event data is written to disk. The normal text/IME path
remains in the viewer. Only modifiers and currently held shortcut keys are
kept until release, deactivation, or entry into a protected field.
"""

import AppKit as A
import Quartz as Q

CMD, CTRL, ALT, SHIFT = map(
    int,
    (
        Q.kCGEventFlagMaskCommand,
        Q.kCGEventFlagMaskControl,
        Q.kCGEventFlagMaskAlternate,
        Q.kCGEventFlagMaskShift,
    ),
)
MODIFIERS = ((CTRL, 0xFFE3), (ALT, 0xFFE7), (SHIFT, 0xFFE1), (CMD, 0xFFE9))
MASK = CMD | CTRL | ALT | SHIFT
# macOS virtual key codes, US physical positions. The remote input source
# interprets the physical combination (including Option and Shift).
PHYSICAL = {
    0: "a",
    1: "s",
    2: "d",
    3: "f",
    4: "h",
    5: "g",
    6: "z",
    7: "x",
    8: "c",
    9: "v",
    10: "§",
    11: "b",
    12: "q",
    13: "w",
    14: "e",
    15: "r",
    16: "y",
    17: "t",
    18: "1",
    19: "2",
    20: "3",
    21: "4",
    22: "6",
    23: "5",
    24: "=",
    25: "9",
    26: "7",
    27: "-",
    28: "8",
    29: "0",
    30: "]",
    31: "o",
    32: "u",
    33: "[",
    34: "i",
    35: "p",
    37: "l",
    38: "j",
    39: "'",
    40: "k",
    41: ";",
    42: chr(92),
    43: ",",
    44: "/",
    45: "n",
    46: "m",
    47: ".",
    49: " ",
    50: "`",
}
SYMBOLS = {k: ord(v) for k, v in PHYSICAL.items()}
SYMBOLS.update(
    {
        36: 0xFF0D,
        48: 0xFF09,
        51: 0xFF08,
        53: 0xFF1B,
        114: 0xFF63,
        115: 0xFF50,
        116: 0xFF55,
        117: 0xFFFF,
        119: 0xFF57,
        121: 0xFF56,
        123: 0xFF51,
        124: 0xFF53,
        125: 0xFF54,
        126: 0xFF52,
        65: 0xFFAE,
        67: 0xFFAA,
        69: 0xFFAB,
        71: 0xFF0B,
        75: 0xFFAF,
        76: 0xFF8D,
        78: 0xFFAD,
        81: 0xFFBD,
        93: 0xA5,
        94: 0x5F,
        95: 0xFFAC,
        110: 0xFF67,
    }
)
SYMBOLS.update(
    {k: 0xFFB0 + i for i, k in enumerate((82, 83, 84, 85, 86, 87, 88, 89, 91, 92))}
)
FUNCTIONS = (
    122,
    120,
    99,
    118,
    96,
    97,
    98,
    100,
    101,
    109,
    103,
    111,
    105,
    107,
    113,
    106,
    64,
    79,
    80,
    90,
)
SYMBOLS.update({k: 0xFFBE + i for i, k in enumerate(FUNCTIONS)})
EVENTS = (Q.kCGEventKeyDown, Q.kCGEventKeyUp, Q.kCGEventFlagsChanged)
TAP_MASK = sum(1 << int(t) for t in EVENTS)
CONTROL_KEYS = (59, 62)  # kVK_Control, kVK_RightControl
CONTROL_TAP_NS = 500_000_000


class Shortcuts:
    def __init__(self, owner, secure):
        self.owner = owner
        self.secure = secure
        self.port = None
        self.source = None
        self.down = {}
        self.mods = 0
        self.enabled = True
        self.retry = 0.0
        self.state = "idle"
        self._control_press = None
        self._control_release = None
        self._hidden_control = None

    def cancel_control_tap(self):
        # A mouse click or chord invalidates a first tap. If a second press
        # was already filtered, still pair it with its physical release.
        self._control_press = self._control_release = None

    def _filter_control(self, event, previous, flags):
        """Filter only the second Control tap locally, after remote sync."""
        code = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
        press, released = self._control_press, self._control_release
        self.cancel_control_tap()
        if getattr(self.owner, "locked", None) is not False:
            self._hidden_control = None
            return False
        if code == self._hidden_control:
            self._hidden_control = None
            return True
        if code not in CONTROL_KEYS or self.down or self._hidden_control is not None:
            return False
        if Q.CGEventGetFlags(event) & Q.kCGEventFlagMaskSecondaryFn:
            return False
        # Use the event's original timestamp so a busy UI cannot turn slow
        # physical presses into a double tap when it drains its event queue.
        now = Q.CGEventGetTimestamp(event)
        if previous == 0 and flags == CTRL:
            if released is not None and 0 <= now - released <= CONTROL_TAP_NS:
                self._hidden_control = code
                return True
            self._control_press = (code, now)
        elif previous == CTRL and not flags and press and press[0] == code:
            if 0 <= now - press[1] <= CONTROL_TAP_NS:
                self._control_release = now
        return False

    def eligible(self):
        o = self.owner
        if (
            not self.enabled
            or not o.focus
            or o.blocked
            or self.secure()
            or not o.app.isActive()
        ):
            return False
        w = o.app.keyWindow()
        return bool(
            w
            and w.isKeyWindow()
            and w.isOnActiveSpace()
            and not w.attachedSheet()
            and o.owns_window(w)
            and A.NSRunLoop.currentRunLoop().currentMode()
            != A.NSEventTrackingRunLoopMode
        )

    def sync(self, flags):
        flags &= MASK
        send = self.owner.session.input.key_event
        for mask, symbol in reversed(MODIFIERS):
            if self.mods & mask and not flags & mask:
                send(False, symbol)
                self.mods &= ~mask
        for mask, symbol in MODIFIERS:
            if flags & mask and not self.mods & mask:
                send(True, symbol)
                self.mods |= mask

    def release(self):
        self.cancel_control_tap()
        self._hidden_control = None
        down, self.down = self.down, {}
        for sym in reversed(list(down.values())):
            if sym:
                self.owner.session.input.key_event(False, sym)
        self.sync(0)

    def key(self, code, flags, press, repeat=False, local=False):
        self.cancel_control_tap()
        flags &= MASK
        if not press:
            if code not in self.down:
                return False
            symbol = self.down.pop(code)
            if symbol:
                self.owner.session.input.key_event(False, symbol)
            self.sync(self.mods & flags)
            return True
        if not (
            flags & (CMD | CTRL | ALT)
            or code in FUNCTIONS
            or (flags & SHIFT and code not in PHYSICAL)
        ):
            return False
        symbol = SYMBOLS.get(code)
        if symbol is None:
            return False
        old = self.mods
        # C/V/X still run the synchronised clipboard path. In particular,
        # do not send an early Cmd-V before a pending upload completes.
        if flags == CMD and code in (8, 9, 7):
            if not local:
                self.down[code] = None
            if not repeat:
                self.owner.command({8: "copy", 9: "paste", 7: "cut"}[code])
            return True
        if code in self.down and not self.down[code]:
            return True
        self.sync(flags)
        send = self.owner.session.input.key_event
        if local:
            # AppKit can deliver an app-directed key without a Quartz key-up.
            send(True, symbol)
            send(False, symbol)
            self.sync(old)
        else:
            self.down[code] = symbol
            send(True, symbol)
        return True

    def callback(self, proxy, kind, event, context):
        try:
            if kind in (
                Q.kCGEventTapDisabledByTimeout,
                Q.kCGEventTapDisabledByUserInput,
            ):
                self.release()
                if self.port and self.eligible():
                    Q.CGEventTapEnable(self.port, True)
                return event
            if not self.port:
                return event
            if not self.eligible():
                if self.down or self.mods:
                    self.release()
                else:
                    self.cancel_control_tap()
                    self._hidden_control = None
                return event
            flags = int(Q.CGEventGetFlags(event)) & MASK
            if kind == Q.kCGEventFlagsChanged:
                # Keep the real modifier lifetime for Cmd-Tab cycling, Shift
                # selections, modifier-click and Ctrl-arrow navigation.
                previous = self.mods
                self.sync(flags)
                if self._filter_control(event, previous, flags):
                    return None
                return event
            self.cancel_control_tap()
            if kind == Q.kCGEventKeyUp and not self.down:
                return event
            # Bare letters are composed in the existing text/IME callbacks.
            if (
                kind == Q.kCGEventKeyDown
                and not flags
                and not Q.CGEventGetFlags(event) & Q.kCGEventFlagMaskSecondaryFn
            ):
                return event
            code = Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventKeycode)
            if self.key(
                code,
                flags,
                kind == Q.kCGEventKeyDown,
                bool(
                    Q.CGEventGetIntegerValueField(event, Q.kCGKeyboardEventAutorepeat)
                ),
            ):
                return None
        except Exception:
            self.release()
        return event

    def close(self):
        if self.port:
            Q.CGEventTapEnable(self.port, False)
        if self.source:
            Q.CFRunLoopRemoveSource(
                Q.CFRunLoopGetMain(), self.source, Q.kCFRunLoopCommonModes
            )
        if self.port:
            Q.CFMachPortInvalidate(self.port)
        self.port = None
        self.source = None
        self.release()
        self.state = "idle"

    def update(self, now):
        if getattr(self.owner, "locked", None) is not False:
            self.cancel_control_tap()
            self._hidden_control = None
        if not self.eligible():
            if self.port or self.down or self.mods:
                self.close()
            self.state = "idle"
            return self.state
        if self.port:
            return self.state
        if now < self.retry:
            return self.state
        self.retry = now + 1
        if not Q.CGPreflightPostEventAccess():
            self.state = "permission"
            return self.state
        try:
            self.port = Q.CGEventTapCreate(
                Q.kCGSessionEventTap,
                Q.kCGHeadInsertEventTap,
                Q.kCGEventTapOptionDefault,
                TAP_MASK,
                self.callback,
                None,
            )
            if self.port is None:
                raise RuntimeError("tap unavailable")
            self.source = Q.CFMachPortCreateRunLoopSource(None, self.port, 0)
            Q.CFRunLoopAddSource(
                Q.CFRunLoopGetMain(), self.source, Q.kCFRunLoopCommonModes
            )
            Q.CGEventTapEnable(self.port, True)
            if not Q.CGEventTapIsEnabled(self.port):
                raise RuntimeError("tap disabled")
            self.state = "active"
        except Exception:
            self.close()
            self.state = "failed"
        return self.state
