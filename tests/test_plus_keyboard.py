"""Exercise Plus's macOS input path without installing a tap or posting keys."""

from pathlib import Path
from string import ascii_lowercase, ascii_uppercase
from types import SimpleNamespace

import glfw
import pytest

A = pytest.importorskip("AppKit")
Q = pytest.importorskip("Quartz")
SHIFT = A.NSEventModifierFlagShift
CMD = A.NSEventModifierFlagCommand


@pytest.fixture
def viewer(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "plus"))
    import bridge
    from shortcuts import PHYSICAL

    monkeypatch.setattr(bridge, "secure", lambda: False)
    b = bridge.Bridge.__new__(bridge.Bridge)
    b.sent = []
    b.session = SimpleNamespace(
        input=SimpleNamespace(key_event=lambda down, sym: b.sent.append((down, sym)))
    )
    b.shortcuts = bridge.Shortcuts(b, bridge.secure)
    b.blocked = False
    b.locked = None
    b.keyboard = True
    b.local = bridge.PIN
    b.owns_window = lambda window: True
    b.consumed = set()
    b.trackpad = SimpleNamespace(cancel=lambda: None)
    b.keycodes = {k: ord(v.upper()) for k, v in PHYSICAL.items() if v.isascii()}
    return b


def event(code, flags, down=True):
    key = Q.CGEventCreateKeyboardEvent(None, code, down)
    Q.CGEventSetFlags(key, flags)
    return A.NSEvent.eventWithCGEvent_(key)


@pytest.mark.parametrize(
    "base,shifted",
    list(
        zip(
            ascii_lowercase + "1234567890-=`[]\\;',./ ",
            ascii_uppercase + '!@#$%^&*()_+~{}|:"<>? ',
        )
    ),
)
def test_pinyin_printable_with_and_without_shift(viewer, base, shifted):
    code = next(k for k, v in viewer.keycodes.items() if v == ord(base.upper()))
    for flags, text in [(SHIFT, shifted), (0, base)]:
        assert viewer.native_key(event(code, flags)) is None
        assert viewer.native_key(event(code, 0, False)) is None
        assert viewer.sent == [(True, ord(text)), (False, ord(text))]
        assert not viewer.consumed
        viewer.sent.clear()


def test_held_shift_and_repeated_slash(viewer):
    keys = viewer.shortcuts
    keys.sync(SHIFT)
    for _ in range(2):
        assert not keys.key(44, SHIFT, True)
        assert viewer.native_key(event(44, SHIFT)) is None
    keys.sync(0)
    assert viewer.native_key(event(44, 0, False)) is None
    assert viewer.sent == (
        [(True, 0xFFE1)] + [(True, ord("?")), (False, ord("?"))] * 2 + [(False, 0xFFE1)]
    )
    assert not viewer.consumed


@pytest.mark.parametrize(
    "source,sync",
    [
        ("com.apple.keylayout.US", True),
        ("com.apple.keylayout.ABC", True),
        ("com.apple.inputmethod.SCIM.ITABC", False),
    ],
)
def test_normal_text_stays_with_glfw(viewer, source, sync):
    viewer.local, viewer.keyboard = source, sync
    key = event(44, SHIFT)
    assert viewer.native_key(key) is key
    assert not viewer.sent and not viewer.consumed


@pytest.mark.parametrize(
    "code,flags,symbol",
    [
        (123, SHIFT, 0xFF51),
        (48, SHIFT, 0xFF09),
        (36, SHIFT, 0xFF0D),
        (6, CMD | SHIFT, ord("z")),
        (44, CMD | SHIFT, ord("/")),
    ],
)
def test_shift_shortcuts_remain_physical(viewer, code, flags, symbol):
    mods = [0xFFE1, 0xFFE9] if flags & CMD else [0xFFE1]
    assert viewer.native_key(event(code, flags)) is None
    assert viewer.native_key(event(code, 0, False)) is None
    assert viewer.sent == (
        [(True, k) for k in mods]
        + [(True, symbol), (False, symbol)]
        + [(False, k) for k in reversed(mods)]
    )
    assert not viewer.consumed and not viewer.shortcuts.mods


@pytest.mark.parametrize("key", [glfw.KEY_LEFT_SHIFT, glfw.KEY_RIGHT_SHIFT])
def test_no_tap_keeps_shift_down_across_selection_and_click(viewer, key):
    assert viewer.key(key, glfw.PRESS, glfw.MOD_SHIFT)
    assert viewer.native_key(event(123, SHIFT)) is None
    assert viewer.native_key(event(123, SHIFT, False)) is None
    viewer.mouse(glfw.PRESS, glfw.MOD_SHIFT)
    viewer.mouse(glfw.RELEASE, glfw.MOD_SHIFT)
    assert viewer.sent == [(True, 0xFFE1), (True, 0xFF51), (False, 0xFF51)]
    assert viewer.key(key, glfw.RELEASE, 0)
    assert viewer.sent[-1] == (False, 0xFFE1)
    assert not viewer.shortcuts.mods


@pytest.mark.parametrize("tap", [None, object()])
def test_shift_held_before_focus_and_released_on_blur(viewer, tap):
    viewer.shortcuts.port = tap
    viewer.mouse(glfw.PRESS, glfw.MOD_SHIFT)
    viewer.mouse(glfw.RELEASE, glfw.MOD_SHIFT)
    assert viewer.sent == [(True, 0xFFE1)]
    viewer.shortcuts.release()
    assert viewer.sent[-1] == (False, 0xFFE1)
    assert not viewer.shortcuts.mods


def test_shift_click_with_no_glfw_press_can_still_release(viewer):
    viewer.mouse(glfw.PRESS, glfw.MOD_SHIFT)
    viewer.mouse(glfw.RELEASE, glfw.MOD_SHIFT)
    changed = event(56, 0, False)
    assert viewer.native_key(changed) is changed
    assert viewer.sent == [(True, 0xFFE1), (False, 0xFFE1)]
    assert not viewer.shortcuts.mods


def test_no_shortcut_forwarding_still_handles_pinyin_text(viewer):
    viewer.shortcuts.enabled = False
    assert not viewer.key(glfw.KEY_RIGHT_SHIFT, glfw.PRESS, glfw.MOD_SHIFT)
    assert viewer.native_key(event(44, SHIFT)) is None
    assert viewer.native_key(event(44, SHIFT, False)) is None
    viewer.mouse(glfw.PRESS, glfw.MOD_SHIFT)
    assert viewer.sent == [(True, ord("?")), (False, ord("?"))]


def test_other_window_keeps_input(viewer):
    viewer.owns_window = lambda window: False
    key = event(44, SHIFT)
    assert viewer.native_key(key) is key
    assert not viewer.sent and not viewer.consumed


def pinyin_event(code, flags, text):
    return A.NSEvent.keyEventWithType_location_modifierFlags_timestamp_windowNumber_context_characters_charactersIgnoringModifiers_isARepeat_keyCode_(
        A.NSEventTypeKeyDown, (1, 1), flags, 0, 0, None, text, text, False, code
    )


@pytest.mark.parametrize("code,flags,text", [
    (43, 0, "，"), (47, 0, "。"), (44, SHIFT, "？"), (18, SHIFT, "！"),
    (42, 0, "、"), (41, 0, "；"), (41, SHIFT, "："), (33, 0, "【"),
    (30, 0, "】"), (33, SHIFT, "「"), (30, SHIFT, "」"), (43, SHIFT, "《"),
    (47, SHIFT, "》"), (25, SHIFT, "（"), (29, SHIFT, "）"),
    (22, SHIFT, "……"), (27, SHIFT, "——"), (50, 0, "·"),
])
@pytest.mark.parametrize("tap", [False, True])
def test_unlocked_pinyin_preserves_punctuation(viewer, monkeypatch, code, flags, text, tap):
    import bridge
    viewer.locked = False
    viewer.shortcuts.port = object() if tap else None
    monkeypatch.setattr(bridge.CF, "CFPreferencesCopyAppValue", lambda *_: False)
    if flags:
        viewer.shortcuts.sync(flags)
    e = pinyin_event(code, flags, text)
    assert viewer.native_key(e) is None
    assert viewer.native_key(event(code, 0, False)) is None
    viewer.shortcuts.sync(0)
    marks = [ord(c) if ord(c) <= 255 else 0x01000000 | ord(c) for c in text]
    expected = [(down, sym) for sym in marks for down in (True, False)]
    if flags:
        expected = [(True, 0xFFE1)] + expected + [(False, 0xFFE1)]
    assert viewer.sent == expected
    assert not viewer.consumed


@pytest.mark.parametrize("mode", ["halfwidth", "secure", "blocked", "locked", "caps", "ascii"])
def test_pinyin_ascii_fallback(viewer, monkeypatch, mode):
    import bridge
    viewer.locked = mode == "locked"
    viewer.blocked = mode == "blocked"
    monkeypatch.setattr(bridge, "secure", lambda: mode == "secure")
    monkeypatch.setattr(bridge.CF, "CFPreferencesCopyAppValue", lambda *_: mode == "halfwidth")
    flags = SHIFT | (A.NSEventModifierFlagCapsLock if mode == "caps" else 0)
    assert viewer.native_key(pinyin_event(44, flags, "?" if mode == "ascii" else "？")) is None
    assert viewer.native_key(event(44, 0, False)) is None
    assert viewer.sent == [(True, ord("?")), (False, ord("?"))]


@pytest.mark.parametrize("code,text", [(0, "a"), (18, "1"), (39, "'"), (49, " "), (44, "/")])
def test_letters_digits_and_syllable_separator_stay_physical(viewer, code, text):
    viewer.locked = False
    assert viewer.native_key(pinyin_event(code, 0, text)) is None
    assert viewer.native_key(event(code, 0, False)) is None
    assert viewer.sent == [(True, ord(text)), (False, ord(text))]
