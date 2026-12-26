"""Exercise double Control routing with fake events, no OS tap or posted input."""

from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("AppKit")
Q = pytest.importorskip("Quartz")
CTRL = int(Q.kCGEventFlagMaskControl)
SHIFT = int(Q.kCGEventFlagMaskShift)
TAP = [(True, 0xFFE3), (False, 0xFFE3)]


@pytest.fixture
def route(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "plus"))
    import shortcuts

    loop = SimpleNamespace(currentMode=lambda: "normal")
    monkeypatch.setattr(shortcuts, "A", SimpleNamespace(
        NSRunLoop=SimpleNamespace(currentRunLoop=lambda: loop),
        NSEventTrackingRunLoopMode="tracking",
    ))
    # No calls to Core Graphics. The fake port is just a truthy token.
    events = SimpleNamespace(
        CGEventGetFlags=lambda e: e.flags,
        CGEventGetTimestamp=lambda e: e.stamp,
        CGEventGetIntegerValueField=lambda e, k: e.code if k == Q.kCGKeyboardEventKeycode else 0,
        CGEventTapEnable=lambda *args: None,
        CFMachPortInvalidate=lambda port: None,
    )
    for attr in ("kCGEventTapDisabledByTimeout", "kCGEventTapDisabledByUserInput",
                 "kCGEventFlagsChanged", "kCGEventKeyDown", "kCGEventKeyUp",
                 "kCGKeyboardEventKeycode", "kCGKeyboardEventAutorepeat",
                 "kCGEventFlagMaskSecondaryFn"):
        setattr(events, attr, getattr(Q, attr))
    monkeypatch.setattr(shortcuts, "Q", events)
    sent = []
    window = SimpleNamespace(isKeyWindow=lambda: True, isOnActiveSpace=lambda: True,
                             attachedSheet=lambda: None)
    owner = SimpleNamespace(
        focus=True, blocked=False, locked=False, secure=False,
        app=SimpleNamespace(isActive=lambda: True, keyWindow=lambda: window),
        owns_window=lambda w: w is window,
        session=SimpleNamespace(input=SimpleNamespace(
            key_event=lambda down, code: sent.append((down, code)))),
    )
    keys = shortcuts.Shortcuts(owner, lambda: owner.secure)
    keys.port = object()

    def send(ms, flags, code=59, kind=Q.kCGEventFlagsChanged):
        e = SimpleNamespace(flags=flags, stamp=ms * 1_000_000, code=code)
        result = keys.callback(None, kind, e, None)
        assert result is None or result is e
        return result is None

    return SimpleNamespace(keys=keys, send=send, sent=sent, owner=owner)


@pytest.mark.parametrize("side", [59, 62])
def test_only_second_local_tap_is_filtered(route, side):
    r = route
    assert not r.send(0, CTRL, side)
    assert not r.send(55, 0, side)
    assert r.sent == TAP
    assert r.send(135, CTRL, side)
    assert r.sent == TAP + TAP[:1]  # No delay or synthetic second press.
    assert r.send(195, 0, side)
    assert r.sent == TAP * 2 and not r.keys.mods
    assert not r.send(245, CTRL, side)
    assert not r.send(305, 0, side)


@pytest.mark.parametrize("first_up,second_down", [(50, 800), (720, 800)])
def test_slow_or_held_control_passes_locally(route, first_up, second_down):
    r = route
    assert not r.send(0, CTRL)
    assert not r.send(first_up, 0)
    assert not r.send(second_down, CTRL)
    assert not r.send(second_down + 50, 0)
    assert r.sent == TAP * 2


@pytest.mark.parametrize("state,value", [
    ("focus", False), ("secure", True), ("blocked", True),
    ("locked", True), ("locked", None),
])
def test_protected_or_inactive_context_cancels_first_tap(route, state, value):
    r = route
    original = getattr(r.owner, state)
    r.send(0, CTRL)
    r.send(50, 0)
    setattr(r.owner, state, value)
    assert not r.send(80, CTRL)
    assert not r.send(110, 0)
    setattr(r.owner, state, original)
    assert not r.send(160, CTRL)
    assert not r.send(205, 0)
    assert r.sent == TAP * (3 if state == "locked" else 2)


@pytest.mark.parametrize("action", ["blur", "secure", "close", "release", "timeout"])
def test_interrupted_second_tap_releases_remote_control_once(route, action):
    r = route
    r.send(0, CTRL)
    r.send(45, 0)
    assert r.send(100, CTRL)
    if action == "blur":
        r.owner.focus = False
        r.keys.update(0.2)
    elif action == "secure":
        r.owner.secure = True
        assert not r.send(115, 0)
    elif action == "timeout":
        assert not r.send(115, 0, kind=Q.kCGEventTapDisabledByTimeout)
    else:
        getattr(r.keys, action)()
    assert not r.send(140, 0)
    assert r.sent == TAP * 2 and not r.keys.mods and not r.keys.down


def test_ctrl_arrow_and_mouse_do_not_arm_dictation(route):
    r = route
    assert not r.send(0, CTRL)
    assert r.send(25, CTRL, 123, Q.kCGEventKeyDown)
    assert r.send(35, CTRL, 123, Q.kCGEventKeyUp)
    assert not r.send(45, 0)
    assert not r.send(100, CTRL)
    r.keys.cancel_control_tap()  # Bridge mouse press
    assert r.keys.mods == CTRL
    assert not r.send(140, 0)
    assert not r.send(200, CTRL)
    assert not r.send(240, 0)
    assert r.sent == TAP[:1] + [(True, 0xFF51), (False, 0xFF51)] + TAP[1:] + TAP * 2


def test_other_key_or_modifier_between_taps_disarms_pair(route):
    r = route
    r.send(0, CTRL)
    r.send(40, 0)
    assert not r.send(70, 0, 0, Q.kCGEventKeyDown)
    assert not r.send(90, 0, 0, Q.kCGEventKeyUp)
    assert not r.send(120, CTRL)
    assert not r.send(160, 0)
    assert not r.send(200, SHIFT, 56)
    assert not r.send(240, 0, 56)
    assert not r.send(270, CTRL)
    assert not r.send(310, 0)
    assert r.sent == TAP * 2 + [(True, 0xFFE1), (False, 0xFFE1)] + TAP


def test_chord_during_second_press_still_reaches_remote(route):
    r = route
    r.send(0, CTRL)
    r.send(40, 0)
    assert r.send(110, CTRL)
    assert r.send(130, CTRL, 8, Q.kCGEventKeyDown)
    assert r.send(160, CTRL, 8, Q.kCGEventKeyUp)
    assert r.send(190, 0)
    assert r.sent == TAP + TAP[:1] + [(True, ord("c")), (False, ord("c"))] + TAP[1:]


@pytest.mark.parametrize("mode", ["permission", "disabled", "other_window"])
def test_unavailable_keyboard_routing_leaves_both_taps_local(route, mode):
    r = route
    if mode == "permission":
        r.keys.port = None
    elif mode == "disabled":
        r.keys.enabled = False
    else:
        r.owner.owns_window = lambda w: False
    for ms, flags in ((0, CTRL), (40, 0), (120, CTRL), (165, 0)):
        assert not r.send(ms, flags)
    assert not r.sent and not r.keys.mods
