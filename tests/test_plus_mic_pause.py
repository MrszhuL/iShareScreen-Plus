"""Drive the desktop audio callback in memory, without loading PortAudio."""

import sys
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
import pytest

from isharescreen.frontend.desktop import audio_sink


@pytest.fixture
def playback(monkeypatch):
    clock = SimpleNamespace(now=10.0)
    monkeypatch.setattr(audio_sink, "time", SimpleNamespace(monotonic=lambda: clock.now))
    # Exercise PCM gating directly. The worker lifecycle and its asynchronous
    # device release are covered separately by test_plus_audio_lifecycle.py.
    sink = audio_sink.AudioSink(jitter_target_s=60.0)
    callback = sink._cb

    def share(active):
        sink.set_microphone_sharing(active)
        if active:
            # The worker clears this signal when it releases the old stream.
            with sink._condition:
                sink._release_stream = False

    def feed(value, frames=4):
        sink.feed(np.full((frames, 2), value, dtype=np.float32))

    def pull(expected, frames=4):
        # A silent callback must overwrite the entire buffer on both channels.
        out = np.full((frames, 2), np.nan, dtype=np.float32)
        callback(out, frames, None, None)
        np.testing.assert_array_equal(out, np.full_like(out, expected))

    try:
        yield clock, share, feed, pull
    finally:
        sink.stop()


def test_inactive_notification_does_not_pause_or_clear_live_audio(playback):
    _, share, feed, pull = playback
    feed(.25, 8)
    feed(.5)
    pull(.25)
    share(False)
    share(False)
    pull(.25)
    pull(.5)
    feed(.75)
    pull(.75)


def test_sharing_discards_partial_head_queue_and_new_audio_without_callbacks(playback):
    clock, share, feed, pull = playback
    feed(.25, 8)
    feed(.5)
    pull(.25)
    share(True)
    feed(.75)
    clock.now += 3
    share(False)
    clock.now += .36
    feed(.125)
    pull(.125)
    pull(0)


def test_sharing_and_release_tail_are_silent_without_replay(playback):
    clock, share, feed, pull = playback
    share(True)
    for now in (10.0, 10.5, 12.0):
        clock.now = now
        feed(.5)
        pull(0)
    share(False)
    clock.now = 12.349
    feed(.75)
    pull(0)
    feed(.25)  # No further callback until the mute interval has elapsed.
    clock.now = 12.351
    feed(.125)
    pull(.125)
    pull(0)


def test_reentering_sharing_cancels_previous_resume(playback):
    clock, share, feed, pull = playback
    share(True)
    share(False)
    clock.now = 10.2
    share(True)
    clock.now = 10.4  # Original release deadline passed during the new session.
    feed(.25)
    pull(0)
    share(False)
    clock.now = 10.74
    feed(.5)
    pull(0)
    clock.now = 10.76
    feed(.75)
    pull(.75)
    pull(0)


def test_duplicate_release_does_not_extend_the_tail(playback):
    clock, share, feed, pull = playback
    share(True)
    share(False)
    clock.now = 10.3
    share(False)
    feed(.25)
    pull(0)
    clock.now = 10.35
    feed(.5)
    pull(.5)
