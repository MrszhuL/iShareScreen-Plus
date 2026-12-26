"""Exercise the desktop render loop using a synthetic clock and offline frame stream."""
import ast
from contextlib import ExitStack
from pathlib import Path
import random
import sys
import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

source = Path(__file__).resolve().parents[1] / "src/isharescreen/frontend/desktop/app.py"
# Import the actual viewer without loading platform, GPU or transport modules.
tree = ast.parse(source.read_text(), filename=str(source))
tree.body = [n for n in tree.body if not (
    isinstance(n, ast.ImportFrom) and (n.level or n.module == "rendercanvas.glfw")
    or isinstance(n, ast.Import) and n.names[0].name in ("glfw", "wgpu")
)]
viewer = {}
exec(compile(tree, source, "exec"), viewer)


def noop(*args):
    pass


class Sim:
    now = 0.
    fresh = False
    uploaded = None
    polls = 0
    attempts = 0
    flushes = 0
    draws = 0
    is_connected = True
    canvas_dims = scaled_dims = server_dims = (320, 200)
    hw_accel = "mock"
    num_tiles = 1
    connect = close = set_cursor_callback = set_frame_wakeup = noop

    def __init__(self, fps, native, frames, *, changes=(), keys=(), cursor=(),
                 fail_at=None, hide_until=0, jitter=0., tiles=1):
        self.native = native
        self.fail_at = fail_at
        self.hide_until = hide_until
        self.jitter = jitter
        self.num_tiles = tiles
        self.keys = []
        self.input = NS(key_event=lambda down, _: self.keys.append(self.now) if down else None)
        if fps is not None:
            self._plus_fps_limit = fps
        self.events = sorted(
            [(t, "frame", i) for i, t in enumerate(frames)]
            + [(t, "change", v) for t, v in changes]
            + [(t, "key", 0) for t in keys] + [(t, "cursor", 0) for t in cursor],
            reverse=True)
        self.displayed = []
        self.slots = [None] * tiles
        self.waits = []
        self._decoder = NS(set_native_display=noop, frame_for_upload=lambda frame: frame)

    def pump(self):
        while self.events and self.events[-1][0] <= self.now:
            _, kind, value = self.events.pop()
            if kind == "frame":
                self.fresh = True
                for i in range(self.num_tiles):
                    self.slots[i] = NS(number=value, width=320, height=200//self.num_tiles)
            elif kind == "change":
                self._plus_fps_limit = value
            elif kind == "key":
                self.key(None, 123, 0, 1, 0)
            else:
                self.cursor(None, True)

    def poll(self):
        self.polls += 1
        assert self.polls < 6000, "busy loop"
        self.pump()

    def wait(self, dt):
        assert 0 < dt <= 1/60
        self.waits.append(dt)
        self.now = min(self.now + dt + self.jitter,
                       self.events[-1][0] if self.events else float("inf"))
        self.pump()

    def wait_for_fresh_tile(self, timeout):
        assert timeout == 0
        fresh, self.fresh = self.fresh, False
        return fresh

    def get_frame(self, index):
        frame, self.slots[index] = self.slots[index], None
        return frame

    def show(self, frame):
        if self.fail_at is not None and self.now >= self.fail_at:
            return False
        self.displayed.append((self.now, frame.number, "native"))
        return True

    def upload(self, _, frame, __):
        self.uploaded = frame.number

    def draw(self, *_):
        self.draws += 1
        if self.uploaded is not None:
            self.displayed.append((self.now, self.uploaded, "wgpu"))
            self.uploaded = None

    def force_draw(self):
        self.attempts += 1
        if self.now >= self.hide_until:
            self.callback()

    def run(self, duration):
        target = NS(width=320, height=200, create_view=noop)
        ctx = NS(get_current_texture=lambda:target, get_preferred_format=lambda _:"bgra8unorm")
        window = NS(_window=1, get_context=lambda _:ctx, close=noop, get_closed=lambda:False,
                    request_draw=lambda cb:setattr(self, "callback", cb), force_draw=self.force_draw)
        renderer = NS(expect_tiles=noop, upload_tile=self.upload, draw=self.draw,
                      source_rect=lambda:(0, 0, 320, 200), content_dims=lambda:self.canvas_dims,
                      set_cursor_scale=noop, set_cursor_pos=noop, _w=320, _h=200,
                      _dbg_tiles={}, _dbg_uv=None)
        queue = NS(submit=lambda _:setattr(self, "flushes", self.flushes + 1))
        warm = NS(prepare_window=lambda *_:window, adapter=NS(info={}), renderer=renderer,
                  window_format="bgra8unorm", device=NS(queue=queue), matches=lambda *_:True)
        glfw = NS(poll_events=self.poll, wait_events_timeout=self.wait, show_window=noop,
                  get_window_size=lambda _:self.canvas_dims, get_framebuffer_size=lambda _:self.canvas_dims,
                  set_window_size=noop, set_window_aspect_ratio=noop, window_should_close=lambda _:False,
                  post_empty_event=noop, set_cursor_pos_callback=noop, set_mouse_button_callback=noop,
                  set_scroll_callback=noop, set_char_callback=noop, PRESS=1, RELEASE=0, REPEAT=2,
                  set_key_callback=lambda _, cb:setattr(self, "key", cb),
                  set_cursor_enter_callback=lambda _, cb:setattr(self, "cursor", cb))
        env = {"ISS_MINI_DESKTOP":"1", "ISS_WGPU_ONLY":"0" if self.native else "1",
               "ISS_GRAB_KEYBOARD":"0", "ISS_PRESENT_FPS":"60"}
        bindings = dict(Session=lambda _: self, glfw=glfw, os=NS(environ=env),
                        time=NS(monotonic=lambda: self.now), sys=NS(platform="darwin"),
                        GLFW_KEY_TO_X11={123: 1})
        modules = {
            "playback":NS(prepare=lambda _:warm), "native_display":NS(Display=lambda _:self),
            "bridge":NS(Bridge=lambda *_:NS(tick=noop, close=noop, key=lambda *_:False)),
            "pointer_guard":NS(PointerBoundary=lambda *_:NS(check=noop), stats={}),
        }
        cfg = NS(host=None, username=None, audio=False, dynamic_resolution=False,
                 advertise=NS(width=320, height=200, hidpi_scale=1))
        with ExitStack() as stack:
            stack.enter_context(patch.dict(sys.modules, modules))
            stack.enter_context(patch.dict(viewer, bindings))
            viewer["_run_viewer"](cfg, resources=stack, auto_quit_secs=duration)
        assert getattr(self, "_plus_presented", 0) == len(self.displayed)
        assert self.waits
        return self


def stream(hz, seconds):
    return [i/hz for i in range(int(seconds*hz))]


class FramePacing(unittest.TestCase):
    rates = (15, 24, 30, 45, 60, 90, 120)

    def test_caps_on_fast_input(self):
        for native in (True, False):
            for fps in self.rates:
                with self.subTest(native=native, fps=fps):
                    frames = Sim(fps, native, stream(240, 2), jitter=.00025).run(2.12).displayed
                    rate = (len(frames) - 1) / (frames[-1][0] - frames[0][0])
                    self.assertAlmostEqual(rate, fps, delta=.3)
                    self.assertEqual(frames[-1][1], 479)
                    self.assertEqual(frames[0][0], 0)
                    self.assertEqual(len({f[1] for f in frames}), len(frames))
                    self.assertEqual({f[2] for f in frames}, {"native" if native else "wgpu"})

    def test_invalid_or_missing_limit_defaults_to_60(self):
        for native in (True, False):
            for limit in (None, -1, 0, 31, "bad"):
                with self.subTest(native=native, limit=limit):
                    sim = Sim(limit, native, stream(120, 2)).run(2.11)
                    self.assertAlmostEqual(len(sim.displayed), 120, delta=1)

    def test_matching_source_rate_preserves_every_frame(self):
        for native in (True, False):
            with self.subTest(native=native):
                sim = Sim(60, native, stream(60, 2)).run(2.11)
                self.assertEqual([f[1] for f in sim.displayed], list(range(120)))

    def test_jitter_and_source_rate_limit(self):
        rng = random.Random(32)
        times = [max(0, t + rng.uniform(-.0008, .0008)) for t in stream(60, 5)]
        for native in (True, False):
            for fps in self.rates:
                with self.subTest(native=native, fps=fps):
                    sim = Sim(fps, native, times, jitter=.0025).run(5.15)
                    first, last = sim.displayed[0], sim.displayed[-1]
                    rate = (len(sim.displayed) - 1) / (last[0] - first[0])
                    self.assertAlmostEqual(rate, min(60, fps), delta=.8)
                    self.assertEqual(last[1], 299)

    def test_input_stays_responsive_while_newest_frame_waits(self):
        keys = [.01, .012, .03, .05, .06]
        for native in (True, False):
            with self.subTest(native=native):
                sim = Sim(15, native, [0., .001, .009, .023], keys=keys).run(.5)
                self.assertEqual(sim.keys, keys)
                self.assertEqual([f[1] for f in sim.displayed], [0, 3])
                self.assertAlmostEqual(sim.displayed[1][0], 1/15, delta=.001)

    def test_rate_changes_apply_during_playback(self):
        for native in (True, False):
            with self.subTest(native=native):
                sim = Sim(15, native, [0, .005, .024, .03, .042],
                          changes=[(.02, 120), (.026, 15)]).run(.3)
                self.assertEqual([f[1] for f in sim.displayed], [0, 1, 4])
                self.assertEqual(sim.displayed[1][0], .02)
                self.assertAlmostEqual(sim.displayed[2][0], .02 + 1/15, delta=.001)

    def test_idle_and_resume(self):
        for native in (True, False):
            with self.subTest(native=native):
                sim = Sim(30, native, [0., .51, .512, .519]).run(1.)
                self.assertEqual([f[1] for f in sim.displayed], [0, 1, 3])
                self.assertGreaterEqual(sim.displayed[-1][0], .51 + 1/30 - .0001)
                idle = Sim(30, native, []).run(.5)
                self.assertFalse(idle.displayed)
                self.assertLess(idle.polls, 110)

    def test_native_display_failure_switches_to_wgpu(self):
        sim = Sim(60, True, [0., .04, .09], fail_at=.03).run(.3)
        self.assertEqual([f[2] for f in sim.displayed], ["native", "wgpu", "wgpu"])

    def test_tiled_cursor_redraws_do_not_count_as_video(self):
        sim = Sim(15, False, [0.], cursor=[.03, .08, .128], tiles=2).run(.3)
        self.assertEqual(len(sim.displayed), 1)
        self.assertGreaterEqual(sim.draws, 3)

    def test_hidden_surface_retries_without_spinning(self):
        sim = Sim(120, False, [0.], hide_until=.11).run(.35)
        self.assertEqual(sim.flushes, 1)
        self.assertEqual(len(sim.displayed), 1)
        self.assertGreaterEqual(sim.displayed[0][0], .11)
        self.assertLess(sim.attempts, 7)


if __name__ == "__main__":
    unittest.main()
