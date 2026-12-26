"""Check native title-bar transitions without opening a window or a Space."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

A = pytest.importorskip("AppKit")


@pytest.mark.parametrize("already_fullscreen", [False, True])
def test_fullscreen_separator_is_scoped_and_restored(monkeypatch, already_fullscreen):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "plus"))
    import bridge

    original = A.NSTitlebarSeparatorStyleLine
    win = Mock()
    win.styleMask.return_value = A.NSWindowStyleMaskFullScreen if already_fullscreen else 0
    win.titlebarSeparatorStyle.return_value = original
    center = Mock()
    callbacks = {}

    def observe(name, window, queue, callback):
        assert window is win and queue is None
        callbacks[name] = callback
        return name

    center.addObserverForName_object_queue_usingBlock_.side_effect = observe
    monkeypatch.setattr(bridge, "A", SimpleNamespace(
        NSNotificationCenter=SimpleNamespace(defaultCenter=lambda: center),
        NSWindowDidEnterFullScreenNotification=A.NSWindowDidEnterFullScreenNotification,
        NSWindowDidExitFullScreenNotification=A.NSWindowDidExitFullScreenNotification,
        NSWindowStyleMaskFullScreen=A.NSWindowStyleMaskFullScreen,
        NSTitlebarSeparatorStyleNone=A.NSTitlebarSeparatorStyleNone,
    ))
    bar = bridge.FullscreenTitlebar(win)
    note = SimpleNamespace(object=lambda: win)
    change = win.setTitlebarSeparatorStyle_
    if already_fullscreen:
        change.assert_called_once_with(A.NSTitlebarSeparatorStyleNone)
    else:
        change.assert_not_called()
    for _ in range(2):
        callbacks[A.NSWindowDidEnterFullScreenNotification](note)
        change.assert_called_with(A.NSTitlebarSeparatorStyleNone)
        callbacks[A.NSWindowDidExitFullScreenNotification](note)
        change.assert_called_with(original)
    callbacks[A.NSWindowDidEnterFullScreenNotification](note)
    bar.close()
    change.assert_called_with(original)
    assert {call.args[0] for call in center.removeObserver_.call_args_list} == set(callbacks)
