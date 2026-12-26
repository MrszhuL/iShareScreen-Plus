"""Regression tests for pointer routing in the full-screen desktop viewer.

Exercise the real pointer callbacks offline with a 1792×1120 window at 2×.
No window, display server, remote session or installed Python packages required.
"""
import ast
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch


root = Path(__file__).resolve().parents[1]
guard_path = root / "plus/pointer_guard.py"
viewer_path = root / "src/isharescreen/frontend/desktop/app.py"

# Only compile the nested handlers. Keep their shared nonlocal state, the
# actual window-to-canvas mapping and the real PointerBoundary implementation.
code = viewer_path.read_text()
names = {"to_canvas", "leave_content", "refresh_position", "on_cursor_pos",
         "on_mouse_button", "on_cursor_enter"}
handlers = [n for n in ast.walk(ast.parse(code)) if isinstance(n, ast.FunctionDef)
            and n.name in names]
assert len(handlers) == len(names) and {n.name for n in handlers} == names
lines = code.splitlines(keepends=True)
setup = """
from __future__ import annotations
def setup():
    glfw_window = object()
    cursor, button_mask = None, 0
    _pointer_in_window, _cursor_dirty = {"v": False}, {"v": False}
    _wheel_accum, _wheel_last_t = [0., 0.], [0.]
    _mw_views, _view_crop = [], [None]
    canvas_w, canvas_h = 3584, 2240
    renderer = NS(source_rect=lambda: (0, 0, canvas_w, canvas_h))
""" + "".join("".join(lines[n.lineno-1:n.end_lineno]) for n in handlers) + """
    boundary = PointerBoundary(glfw_window, leave_content, glfw)
    return on_cursor_pos, on_mouse_button, on_cursor_enter, boundary
"""


class FullscreenPointer(unittest.TestCase):
    def setUp(self):
        g = self.g = NS(FOCUSED=1, HOVERED=2, PRESS=1, RELEASE=0,
                        focused=True, hovered=True, pos=(1619, 15))
        g.get_window_attrib = lambda w, f: g.focused if f == g.FOCUSED else g.hovered
        g.get_cursor_pos = lambda w: g.pos
        g.get_window_size = lambda w: (1792, 1120)
        guard = ModuleType("pointer_guard")
        with patch.dict(sys.modules, {"glfw": g}):
            exec(compile(guard_path.read_text(), guard_path, "exec"), vars(guard))
        # Mock the native event, keeping the AppKit classification code real.
        self.event = Mock()
        self.event.type.return_value = 5
        self.event.windowNumber.return_value = 0
        self.event.window.return_value = None
        app = NS(currentEvent=lambda: self.event)
        kit = NS(NSApplication=NS(sharedApplication=lambda: app), NSEventTypeMouseMoved=5)
        modules = patch.dict(sys.modules, {"AppKit": kit})
        modules.start()
        self.addCleanup(modules.stop)
        self.events, self.trackpad = [], Mock()
        scope = dict(NS=NS, glfw=g, glfw_button_to_rfb_bit=lambda b: 1 << b,
                     PointerBoundary=guard.PointerBoundary, mouse_stats=guard.stats,
                     mac_services=NS(trackpad=self.trackpad, mouse=Mock()),
                     session=NS(input=NS(pointer_event=lambda *a: self.events.append(a))))
        exec(setup, scope)
        self.move, self.button, self.enter, self.boundary = scope["setup"]()

    def press(self):
        self.button(None, 0, self.g.PRESS, 0)

    def release(self):
        self.button(None, 0, self.g.RELEASE, 0)

    def test_windowless_jump_does_not_move_or_release(self):
        self.press()
        for _ in range(2):
            self.move(None, 1619, 1090)
        self.boundary.check()
        self.assertEqual(self.events, [(1, 3238, 30)])
        self.assertTrue(self.boundary.inside)
        self.trackpad.cancel.assert_not_called()
        self.trackpad.move.assert_not_called()
        self.g.pos = (1620, 17)
        self.move(None, *self.g.pos)
        self.release()
        self.release()
        self.assertEqual(self.events, [(1, 3238, 30), (1, 3240, 34), (0, 3240, 34)])

    def test_stationary_click_releases_at_menu(self):
        self.press()
        self.move(None, 1619, 1090)
        self.release()
        self.assertEqual(self.events, [(1, 3238, 30), (0, 3238, 30)])

    def test_real_drag_can_cross_entire_screen_in_one_step(self):
        self.press()
        self.g.pos = (1619, 1090)
        self.move(None, *self.g.pos)
        self.release()
        self.assertEqual(self.events, [(1, 3238, 30), (1, 3238, 2180), (0, 3238, 2180)])

    def test_window_backed_drag_preserves_queued_event(self):
        self.event.windowNumber.return_value = 23
        self.event.window.return_value = object()
        self.press()
        self.move(None, 1619, 1090)
        self.assertEqual(self.events, [(1, 3238, 30), (1, 3238, 2180)])

    def test_mouse_dragged_is_not_a_windowless_mouse_moved(self):
        self.event.type.return_value = 6
        self.press()
        self.move(None, 1619, 1090)
        self.assertEqual(self.events, [(1, 3238, 30), (1, 3238, 2180)])

    def test_hover_moves_without_buttons(self):
        self.event.windowNumber.return_value = 23
        self.event.window.return_value = object()
        self.move(None, 1619, 1090)
        self.move(None, *self.g.pos)
        self.assertEqual(self.events, [(0, 3238, 2180), (0, 3238, 30)])

    def test_quick_tap_with_delayed_windowless_move(self):
        for y in (9, 15, 21):
            with self.subTest(y=y):
                self.events.clear()
                self.g.pos = (1619, y)
                self.press()
                self.release()
                self.move(None, 1619, 1076 + y)
                self.assertEqual(self.events, [(1, 3238, 2 * y), (0, 3238, 2 * y)])
                self.assertTrue(self.boundary.inside)
                self.g.pos = (1619, 1076 + y)
                self.move(None, *self.g.pos)
                self.assertEqual(self.events[-1], (0, 3238, 2 * (1076 + y)))

    def test_half_height_and_upward_motion_are_valid(self):
        self.press()
        self.move(None, 1619, 575)  # exactly half a window below y=15
        self.g.pos = (1619, 1090)
        self.move(None, 1619, 15)
        self.assertEqual(self.events, [(1, 3238, 30), (1, 3238, 1150), (1, 3238, 30)])

    def test_real_exit_releases_once_at_last_valid_position(self):
        for reason in ("focus", "occluded", "physical", "event"):
            with self.subTest(reason=reason):
                self.events.clear()
                self.g.focused = self.g.hovered = True
                self.g.pos = (1619, 15)
                self.press()
                self.move(None, 1619, 1090)
                if reason == "focus":
                    self.g.focused = False
                elif reason == "occluded":
                    self.g.hovered = False
                elif reason == "physical":
                    self.g.pos = (1619, -1)
                self.move(None, 1619, 1120 if reason == "event" else 1090)
                self.assertFalse(self.boundary.inside)
                self.enter(None, 0)
                self.enter(None, 0)
                self.g.focused = self.g.hovered = True
                self.g.pos = (900, 800)
                self.enter(None, 1)
                self.release()
                self.assertEqual(self.events, [(1, 3238, 30), (0, 3238, 30)])


if __name__ == "__main__":
    unittest.main()
