"""Regression checks for the viewer audio lifecycle without opening real devices."""

from contextlib import contextmanager
import importlib.util
import os
from pathlib import Path
import sys
import threading
import time
from types import ModuleType
import unittest
from unittest.mock import patch

import numpy as np


source = os.environ.get("AUDIO_SINK_SOURCE")
if not source:
    source = Path(__file__).resolve().parents[1] / "src/isharescreen/frontend/desktop/audio_sink.py"
spec = importlib.util.spec_from_file_location("viewer_audio_under_test", source)
audio_sink = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = audio_sink
spec.loader.exec_module(audio_sink)

FRAMES = 240
SILENCE = np.zeros((FRAMES, 2), dtype=np.float32)
SOUND = np.full_like(SILENCE, 0.25)
EMPTY = np.empty((0, 2), dtype=np.float32)


class FakeStream:
    def __init__(self, audio_backend, callback, finished_callback):
        self.backend = audio_backend
        self.callback = callback
        self.finished_callback = finished_callback
        self.active = False
        self.closed = threading.Event()
        self.started = threading.Event()
        self.events = [("open", threading.get_ident())]

    def start(self, **options):
        self.events.append(("start", threading.get_ident()))
        if self.backend.fail_start:
            raise RuntimeError("synthetic start failure")
        self.active = True
        self.started.set()
        return self

    def stop(self, **options):
        self.events.append(("stop", threading.get_ident()))
        if self.backend.fail_stop:
            raise RuntimeError("synthetic stop failure")
        self.active = False
        if self.finished_callback is not None:
            self.finished_callback()
        return self

    def abort(self, **options):
        return self.stop(**options)

    def close(self, **options):
        self.events.append(("close", threading.get_ident()))
        self.active = False
        self.closed.set()

    def render(self, frames=FRAMES):
        output = np.full((frames, 2), -1, dtype=np.float32)
        self.callback(output, frames, None, None)
        return output


class FakeBackend(ModuleType):
    def __init__(self):
        super().__init__("sounddevice")
        self.streams = []
        self.fail_start = False
        self.fail_stop = False
        self.open_gate = threading.Event()
        self.open_gate.set()

    def OutputStream(self, *, callback, finished_callback=None, **options):
        stream = FakeStream(self, callback, finished_callback)
        self.streams.append(stream)
        if not self.open_gate.wait(4):
            raise RuntimeError("test never released the simulated stream open")
        return stream


@contextmanager
def mocked_backend():
    backend = FakeBackend()
    with patch.dict(sys.modules, {"sounddevice": backend}):
        yield backend


class AudioLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.mocks = mocked_backend()
        self.backend = self.mocks.__enter__()
        self.addCleanup(self.mocks.__exit__, None, None, None)

    def make_sink(self, **options):
        sink = audio_sink.AudioSink(**options)
        self.addCleanup(sink.stop)
        self.addCleanup(self.backend.open_gate.set)
        return sink

    def until(self, predicate, message):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.003)
        self.fail(message)

    def started_stream(self, number):
        self.until(
            lambda: len(self.backend.streams) >= number,
            "Audio output stream was never created",
        )
        stream = self.backend.streams[number - 1]
        self.assertTrue(stream.started.wait(2), "Audio stream never started")
        return stream

    def silent_period(self, sink, duration=0.14):
        deadline = time.monotonic() + duration
        while time.monotonic() < deadline:
            sink.feed(SILENCE)
            time.sleep(0.012)

    def test_silence_does_not_open_and_audio_uses_one_controller(self):
        sink = self.make_sink()
        sink.start()
        sink.start()
        sink.feed(EMPTY)
        self.silent_period(sink)
        self.assertEqual(self.backend.streams, [])

        sink.feed(SOUND)
        stream = self.started_stream(1)
        stream.render()  # Drain the initial packet if it is still queued.
        sink.feed(SOUND)
        np.testing.assert_array_equal(stream.render(), SOUND)

        for _ in range(5):
            sink.feed(SOUND)
        self.assertEqual(len(self.backend.streams), 1)
        sink.stop()
        sink.stop()
        sink.feed(SOUND)
        sink.start()

        actions = [action for action, _ in stream.events]
        self.assertEqual(actions.count("start"), 1)
        self.assertEqual(actions.count("close"), 1)
        self.assertEqual(len({tid for _, tid in stream.events}), 1)
        self.assertNotEqual(stream.events[0][1], threading.get_ident())
        self.assertEqual(len(self.backend.streams), 1)

    def test_mute_releases_stream_and_discards_buffer(self):
        sink = self.make_sink()
        sink.start()
        sink.feed(SOUND)
        first = self.started_stream(1)

        sink.set_muted(True)
        self.assertTrue(first.closed.wait(2), "Mute left the stream open")
        np.testing.assert_array_equal(first.render(), SILENCE)
        for _ in range(4):
            sink.feed(SOUND)
            time.sleep(0.015)
        self.assertEqual(len(self.backend.streams), 1)

        sink.set_muted(False)
        self.silent_period(sink)
        self.assertEqual(len(self.backend.streams), 1, "Unmute opened an idle device")
        sink.feed(SOUND * 2)
        second = self.started_stream(2)
        output = second.render()
        self.assertFalse(np.any(output == SOUND), "Audio from before mute replayed")
        self.assertTrue(first.closed.is_set())
        self.assertFalse(second.closed.is_set())

    def test_idle_stream_closes_despite_continued_silence(self):
        sink = self.make_sink(idle_timeout_s=0.12)
        sink.start()
        sink.feed(SOUND)
        first = self.started_stream(1)
        first.render()
        self.silent_period(sink, 0.4)
        self.assertTrue(first.closed.is_set(), "Silence prevented idle device release")
        self.assertEqual(len(self.backend.streams), 1)

        sink.feed(SOUND)
        self.started_stream(2)

    def test_idle_reopen_drops_partially_rendered_audio(self):
        sink = self.make_sink(idle_timeout_s=0.16)
        sink.start()
        sink.feed(SOUND)
        first = self.started_stream(1)
        first.render()
        sink.feed(SOUND)
        np.testing.assert_array_equal(first.render(FRAMES // 2), SOUND[:FRAMES // 2])
        self.assertTrue(first.closed.wait(2))

        sink.feed(SOUND * 2)
        second = self.started_stream(2)
        output = second.render()
        self.assertFalse(np.any(output == SOUND), "Audio from the closed stream replayed")

    def test_mic_sharing_and_manual_mute_are_independent(self):
        sink = self.make_sink()
        sink.start()
        sink.feed(SOUND)
        first = self.started_stream(1)
        with patch.object(audio_sink, "MIC_RETURN_TAIL_S", 0.16):
            sink.set_microphone_sharing(True)
            self.assertTrue(first.closed.wait(2))
            sink.feed(SOUND)
            sink.set_microphone_sharing(False)
            sink.feed(SOUND)
            time.sleep(0.05)
            self.assertEqual(len(self.backend.streams), 1)

            sink.set_muted(True)
            time.sleep(0.18)
            sink.feed(SOUND)
            time.sleep(0.04)
            self.assertEqual(len(self.backend.streams), 1)

            sink.set_muted(False)
            sink.feed(SOUND)
            self.started_stream(2)

    def test_failed_start_closes_stream(self):
        sink = self.make_sink()
        self.backend.fail_start = True
        sink.start()
        sink.feed(SOUND)
        self.until(lambda: bool(self.backend.streams), "No stream open attempt")
        self.assertTrue(self.backend.streams[0].closed.wait(2))
        self.assertIn("start", [event for event, _ in self.backend.streams[0].events])
        self.assertFalse(self.backend.streams[0].started.is_set())

    def test_failed_stop_still_closes_once(self):
        sink = self.make_sink()
        sink.start()
        sink.feed(SOUND)
        stream = self.started_stream(1)
        self.backend.fail_stop = True
        sink.stop()
        sink.stop()
        self.assertEqual([action for action, _ in stream.events].count("close"), 1)

    def test_mute_during_open_releases_stale_open(self):
        sink = self.make_sink()
        self.backend.open_gate.clear()
        sink.start()
        sink.feed(SOUND)
        self.until(lambda: bool(self.backend.streams), "No stream open attempt")
        stream = self.backend.streams[0]

        mute = threading.Thread(target=sink.set_muted, args=(True,))
        mute.start()
        try:
            mute.join(timeout=0.4)
            self.assertFalse(mute.is_alive(), "Mute waited for blocked device open")
        finally:
            self.backend.open_gate.set()
            mute.join(timeout=2)

        self.assertTrue(stream.closed.wait(2))
        self.assertEqual(len(self.backend.streams), 1)
        np.testing.assert_array_equal(stream.render(), SILENCE)

    def test_stop_before_start_is_safe(self):
        sink = self.make_sink()
        sink.stop()
        sink.stop()
        sink.start()
        sink.feed(SOUND)
        time.sleep(0.1)
        self.assertEqual(self.backend.streams, [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
