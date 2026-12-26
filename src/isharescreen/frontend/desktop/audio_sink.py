"""Desktop audio playback with a bounded jitter buffer.

The RX thread queues decoded audio. A dedicated worker opens or closes the
PortAudio stream. The PortAudio callback only drains the queue. Silence from
the host leaves the device closed until audible PCM arrives.
"""
from __future__ import annotations

import logging
import sys
import threading
import time
from collections import deque
from typing import Optional

import numpy as np


log = logging.getLogger(__name__)


# Wall-clock target: callback aims to keep ≈40 ms of audio queued
# ahead, so a single 5 ms PortAudio block can underrun without an
# audible glitch. Lower → tighter sync, more dropouts; higher → safer
# audio, more lip-sync slip.
JITTER_TARGET_S = 0.040
# Anything older than this since `feed()` enqueued it is dropped at the
# head of the queue. Picked so a single Wi-Fi reorder of ≤60 ms never
# triggers the drop, but a ≥100 ms stall drops the backlog instead of
# replaying it half a second behind the video.
SLACK_LATE_S = 0.060
# PortAudio block size in frames. 240 @ 48 kHz = 5 ms. Smaller blocks
# = lower output latency at the cost of more callback wake-ups.
DEFAULT_BLOCKSIZE = 240
# Max chunks queued before we start dropping at the tail in `feed()`.
# Sized at 50 × ~10 ms ≈ 500 ms — far above JITTER_TARGET_S, so the
# normal callback-side drop path handles steady-state pressure;
# this is just a hard upper bound to stop runaway memory growth if
# the playback callback dies.
MAX_QUEUE_CHUNKS = 50
# Allow the final BlackHole samples to clear the return audio path after
# the remote microphone writer exits. Never buffer them for later playback.
MIC_RETURN_TAIL_S = 0.35
OUTPUT_IDLE_S = 3.0
OUTPUT_RETRY_S = 3.0
PLAYBACK_THREAD = "iss-playback"


class AudioSink:
    """One local output stream at a time, owned by the playback worker."""

    def __init__(
        self,
        sample_rate: int = 48_000,
        channels: int = 2,
        blocksize: int = DEFAULT_BLOCKSIZE,
        jitter_target_s: float = JITTER_TARGET_S,
        slack_late_s: float = SLACK_LATE_S,
        idle_timeout_s: float = OUTPUT_IDLE_S,
    ) -> None:
        self._sr = sample_rate
        self._ch = channels
        self._blocksize = blocksize
        self._max_age = jitter_target_s + slack_late_s
        self._idle_timeout = idle_timeout_s

        self._queue: deque[tuple[float, np.ndarray]] = deque()
        self._condition = threading.Condition()
        self._worker: Optional[threading.Thread] = None
        self._muted = False
        self._closed = False
        self._release_stream = False
        self._stream_finished = False
        self._play_after = 0.0
        self._last_sound = float("-inf")
        # In-flight chunk being drained across multiple callbacks.
        self._head: Optional[np.ndarray] = None
        self._head_off = 0
        # Counters for end-of-session diagnostic only — incremented
        # inside the lock alongside the queue mutation, so they're
        # consistent without their own atomics.
        self._feed_count = 0
        self._frames_played = 0
        self._frames_silence = 0
        # Peak amplitude over the session, measured in feed() on the
        # RX thread (not the RT callback), so it adds zero cost to
        # PortAudio's deadline-sensitive path. Lets us tell "Apple
        # sent decoded-near-zero filler" from "Apple sent real sound."
        self._peak = 0.0

    def start(self) -> None:
        """Start the controller without opening a device."""
        with self._condition:
            if self._worker is None and not self._closed:
                worker = threading.Thread(target=self._run, name=PLAYBACK_THREAD, daemon=True)
                worker.start()
                self._worker = worker

    def _clear_queue(self) -> None:
        self._queue.clear()
        self._head = None
        self._head_off = 0

    def set_muted(self, muted: bool) -> None:
        with self._condition:
            self._muted = muted
            if muted:
                self._clear_queue()
                self._release_stream = True
            self._condition.notify()

    def set_microphone_sharing(self, active: bool) -> None:
        """Pause remote playback while forwarding the local microphone."""
        with self._condition:
            if active:
                self._play_after = float("inf")
                self._clear_queue()
                self._release_stream = True
            elif self._play_after == float("inf"):
                self._play_after = time.monotonic() + MIC_RETURN_TAIL_S
            self._condition.notify()

    def feed(self, pcm: np.ndarray) -> None:
        """Push one decoded PCM chunk. Called from the proxy's audio
        RX thread; never blocks the render thread.

        Accepts `(N, 2)` float32 stereo. Anything else is reshaped if
        possible, dropped if not.
        """
        if pcm is None or pcm.size == 0:
            return
        # Be liberal in what we accept: a (N,) mono array gets
        # duplicated, a (N, 1) array too. Anything else is dropped.
        if pcm.ndim == 1:
            pcm = np.repeat(pcm[:, None], self._ch, axis=1)
        elif pcm.ndim == 2 and pcm.shape[1] == 1 and self._ch == 2:
            pcm = np.repeat(pcm, 2, axis=1)
        elif pcm.ndim != 2 or pcm.shape[1] != self._ch:
            return
        if pcm.dtype != np.float32:
            pcm = pcm.astype(np.float32, copy=False)
        if not pcm.flags["C_CONTIGUOUS"]:
            pcm = np.ascontiguousarray(pcm)

        # Apple's PT=101 stream sends decoded-to-zero PCM whenever the
        # host has nothing playing — every sample exact 0.0, ~50 pkt/s.
        # Skip silent chunks rather than burn the queue + PortAudio
        # callback playing literal zeros; output is bit-identical to
        # the underflow-fill path the callback already runs when the
        # queue is empty.
        if not pcm.any():
            return

        chunk_peak = float(np.abs(pcm).max())
        with self._condition:
            now = time.monotonic()
            if self._closed or self._muted or now < self._play_after:
                return
            if len(self._queue) >= MAX_QUEUE_CHUNKS:
                self._queue.popleft()
            self._queue.append((now, pcm))
            self._last_sound = now
            self._condition.notify()
            self._feed_count += 1
            if chunk_peak > self._peak:
                self._peak = chunk_peak

    def stop(self) -> None:
        """Release the playback stream when the viewer disconnects."""
        with self._condition:
            if self._closed:
                return
            self._closed = True
            self._clear_queue()
            self._condition.notify()
            worker = self._worker
        if worker is None:
            return
        worker.join(timeout=2.0)
        if worker.is_alive():
            log.warning("audio playback cleanup is waiting for the device")
            return
        total = self._frames_played + self._frames_silence
        underflow = self._frames_silence / total if total else 0.0
        peak_db = 20.0 * float(np.log10(self._peak)) if self._peak > 0 else -120.0
        log.info(
            "audio sink stopped: %d feeds, %d frames played "
            "(%.1f%% silence, peak=%.1f dBFS)",
            self._feed_count, self._frames_played, underflow * 100.0, peak_db,
        )

    def _finished(self) -> None:
        with self._condition:
            self._stream_finished = True
            self._condition.notify()

    def _close_stream(self, stream) -> None:
        try:
            stream.abort(ignore_errors=False)
        except Exception:
            log.debug("audio output abort failed", exc_info=True)
        try:
            stream.close(ignore_errors=False)
        except Exception:
            log.warning("audio output close failed", exc_info=True)
        finally:
            # Samples buffered by the next feed can stay, but never replay
            # a partially drained chunk from the previous stream.
            with self._condition:
                self._head = None
                self._head_off = 0

    def _run(self) -> None:
        stream = None
        retry_at = 0.0
        try:
            while True:
                with self._condition:
                    if self._closed:
                        return
                    now = time.monotonic()
                    blocked = self._muted or now < self._play_after
                    inactive = now - self._last_sound >= self._idle_timeout
                    release = self._release_stream or self._stream_finished
                    if stream is not None and self._stream_finished:
                        retry_at = now + OUTPUT_RETRY_S
                    self._release_stream = False
                    self._stream_finished = False
                    if stream is not None:
                        if not (blocked or inactive or release):
                            self._condition.wait(self._last_sound + self._idle_timeout - now)
                            continue
                    else:
                        fresh = self._queue and now - self._queue[-1][0] <= self._max_age
                        if blocked or inactive or not fresh:
                            self._condition.wait()
                            continue
                        if now < retry_at:
                            self._condition.wait(retry_at - now)
                            continue

                # Core Audio calls can block. Keep them outside the lock and
                # off both the RX and window threads.
                if stream is not None:
                    self._close_stream(stream)
                    stream = None
                    continue

                try:
                    import sounddevice as sd

                    stream = sd.OutputStream(
                        samplerate=self._sr,
                        channels=self._ch,
                        dtype="float32",
                        blocksize=self._blocksize,
                        latency="low",
                        callback=self._cb,
                        finished_callback=self._finished,
                    )
                    with self._condition:
                        canceled = self._closed or self._release_stream
                    if not canceled:
                        stream.start()
                except Exception as exc:
                    log.warning("audio output unavailable: %s", exc)
                    if stream is not None:
                        self._close_stream(stream)
                        stream = None
                    retry_at = time.monotonic() + OUTPUT_RETRY_S
        finally:
            if stream is not None:
                self._close_stream(stream)

    # -- PortAudio callback (RT thread) ------------------------------

    def _cb(self, outdata: np.ndarray, frames: int, _time_info, status) -> None:
        """Pull `frames` samples into `outdata`. Runs on PortAudio's
        own high-priority thread; we re-acquire the GIL only because
        `sounddevice` uses a Python callback, so keep the body to
        numpy slicing + a deque popleft. No allocations, no logging
        on the steady path."""
        if status:
            # Underflow / overflow flag from the OS; usually fine to
            # ignore but log at DEBUG so it's available when someone
            # actively chases a glitch.
            log.debug("portaudio status: %s", status)

        # Drop chunks older than the jitter target + late-slack. This
        # keeps a network or thread stall from playing ancient audio
        # half a second behind the video once it recovers.
        now = time.monotonic()
        cutoff = now - self._max_age
        with self._condition:
            if self._closed or self._muted or self._release_stream or now < self._play_after:
                outdata.fill(0.0)
                self._frames_silence += frames
                return
            while self._queue and self._queue[0][0] < cutoff:
                self._queue.popleft()
            self._drain_locked(outdata, frames)

    def _drain_locked(self, outdata, frames):
        idx = 0
        while idx < frames:
            if self._head is None:
                if not self._queue:
                    break
                _, self._head = self._queue.popleft()
                self._head_off = 0
            avail = len(self._head) - self._head_off
            need = frames - idx
            n = avail if avail < need else need
            outdata[idx:idx + n] = self._head[self._head_off:self._head_off + n]
            idx += n
            self._head_off += n
            if self._head_off >= len(self._head):
                self._head = None
                self._head_off = 0

        if idx < frames:
            outdata[idx:].fill(0.0)
            self._frames_silence += frames - idx
        self._frames_played += idx


def make_audio_sink() -> AudioSink:
    sink = AudioSink()
    sink.start()
    return sink


def terminate_audio_before_process_exit() -> None:
    """Run the bundled sounddevice cleanup before the CLI uses os._exit."""
    sd = sys.modules.get("sounddevice")
    if sd is None:
        return
    if any(thread.name in (PLAYBACK_THREAD, "iss-mic") for thread in threading.enumerate()):
        log.warning("audio worker is still exiting; skipping PortAudio termination")
        return
    try:
        sd._exit_handler()
    except Exception:
        log.warning("PortAudio termination failed", exc_info=True)


__all__ = ["AudioSink", "make_audio_sink", "terminate_audio_before_process_exit"]
