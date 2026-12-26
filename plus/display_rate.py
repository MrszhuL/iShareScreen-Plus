"""Live, local presentation limits shared with the Swift launcher."""
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

import AppKit as A

LEVELS = (15, 24, 30, 45, 60, 90, 120)
DEFAULT = 60
PREFERENCE = Path.home() / "Library/Application Support/iShareScreen Plus Open/frame-limit.txt"


def load_limit(current=DEFAULT):
    try:
        raw = PREFERENCE.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return DEFAULT
    except (OSError, UnicodeError):
        return current
    return int(raw) if raw in {str(n) for n in LEVELS} else DEFAULT


def save_limit(value):
    if value not in LEVELS:
        raise ValueError(value)
    PREFERENCE.parent.mkdir(exist_ok=True, parents=True, mode=0o700)
    with NamedTemporaryFile(dir=PREFERENCE.parent, mode="w", delete=False) as f:
        try:
            f.write(str(value))
            f.flush()
            os.replace(f.name, PREFERENCE)
        finally:
            Path(f.name).unlink(missing_ok=True)


class DisplayRate:
    """Count submitted video frames, excluding cursor-only repaints."""
    def __init__(self, session, item, target):
        self.session = session
        self.item = item
        self.next_read = self.last_time = self.last_count = 0
        self.cap = None
        self.choices = {}
        menu = A.NSMenu.alloc().initWithTitle_("帧率上限")
        menu.setAutoenablesItems_(False)
        item.setSubmenu_(menu)
        self.meter = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
            "实际帧率测量中", None, "")
        self.meter.setEnabled_(False)
        menu.addItem_(self.meter)
        menu.addItem_(A.NSMenuItem.separatorItem())
        for value in LEVELS:
            title = f"{value} FPS" + ("（默认）" if value == DEFAULT else "")
            option = A.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(
                title, "invoke:", "")
            option.setTarget_(target)
            option.setTag_(len(target.commands))
            target.commands.append(f"fps{value}")
            menu.addItem_(option)
            self.choices[value] = option
        self.apply(load_limit())

    def apply(self, value):
        if self.cap == value:
            return
        self.cap = self.session._plus_fps_limit = value
        self.item.setTitle_(f"帧率上限  ·  {value} FPS")
        for rate, option in self.choices.items():
            option.setState_(int(value == rate))
        self.meter.setTitle_("实际帧率测量中")
        self.last_time = 0

    def select(self, value):
        save_limit(value)
        self.apply(value)

    def tick(self, now):
        if now >= self.next_read:
            self.next_read = now + 0.45
            self.apply(load_limit(self.cap))
        count = getattr(self.session, "_plus_presented", 0)
        if not self.last_time or count < self.last_count:
            self.last_time, self.last_count = now, count
        elif now - self.last_time >= 1:
            actual = (count - self.last_count) / (now - self.last_time)
            self.session._plus_actual_fps = round(actual, 1)
            self.meter.setTitle_(f"实际 {actual:.1f} FPS" if count > self.last_count else "画面静止 · 0 FPS")
            self.last_time, self.last_count = now, count
