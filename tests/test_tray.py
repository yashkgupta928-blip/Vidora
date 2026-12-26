"""Tray helper tests. They need no display: pystray and Pillow are replaced by small fakes."""
import os
import sys
import threading
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import vidora_tray  # noqa: E402


def fake_libs(run=None):
    """Build fake pystray and PIL modules. `run` replaces Icon.run, to simulate failures."""
    pystray = types.ModuleType("pystray")
    created = {}

    class MenuItem:
        def __init__(self, text, action, default=False):
            self.text, self.action, self.default = text, action, default

    class Menu:
        def __init__(self, *items):
            self.items = items

    class Icon:
        def __init__(self, name, image, title, menu):
            self.name, self.image, self.title, self.menu = name, image, title, menu
            self.stopped = threading.Event()
            created["icon"] = self

        def run(self):
            if run:
                return run(self)
            self.stopped.wait(5)

        def stop(self):
            self.stopped.set()

    pystray.MenuItem, pystray.Menu, pystray.Icon = MenuItem, Menu, Icon

    pil = types.ModuleType("PIL")
    image_mod = types.ModuleType("PIL.Image")
    draw_mod = types.ModuleType("PIL.ImageDraw")

    class FakeImage:
        def convert(self, _mode):
            return self

        def resize(self, _size):
            return self

    class Draw:
        def rounded_rectangle(self, *a, **k):
            pass

        def polygon(self, *a, **k):
            pass

    image_mod.new = lambda *a, **k: FakeImage()
    image_mod.open = lambda *a, **k: FakeImage()
    draw_mod.Draw = lambda _img: Draw()
    pil.Image, pil.ImageDraw = image_mod, draw_mod
    mods = {"pystray": pystray, "PIL": pil, "PIL.Image": image_mod, "PIL.ImageDraw": draw_mod}
    return mods, created


class TrayTests(unittest.TestCase):
    def test_not_available_without_the_libraries(self):
        with mock.patch.dict(sys.modules, {"pystray": None}):
            self.assertFalse(vidora_tray.Tray.available())
            tray = vidora_tray.Tray()
            self.assertFalse(tray.start())
            self.assertIn("not installed", tray.error)

    def test_a_broken_backend_import_counts_as_not_available(self):
        real_import = __import__

        def fake_import(name, *args, **kwargs):
            if name == "pystray":
                raise ValueError("no tray backend on this platform")  # what pystray does on some desktops
            return real_import(name, *args, **kwargs)

        with mock.patch.dict(sys.modules):
            sys.modules.pop("pystray", None)
            with mock.patch("builtins.__import__", side_effect=fake_import):
                self.assertFalse(vidora_tray.Tray.available())

    def test_menu_callbacks_only_queue_events(self):
        mods, created = fake_libs()
        with mock.patch.dict(sys.modules, mods):
            tray = vidora_tray.Tray("Vidora", "", {"accent": "#123456", "bg": "#ffffff"})
            self.assertTrue(tray.available())
            self.assertTrue(tray.start())
            icon = created["icon"]
            self.assertEqual(icon.title, "Vidora")
            items = {item.text: item for item in icon.menu.items}
            self.assertTrue(items["Open Vidora"].default)
            items["Open Vidora"].action()
            items["Quit"].action()
            self.assertEqual(tray.poll(), [vidora_tray.OPEN, vidora_tray.QUIT])
            self.assertEqual(tray.poll(), [])
            tray.stop()
            self.assertTrue(icon.stopped.wait(2))
            self.assertFalse(tray.running)

    def test_a_tray_that_cannot_run_reports_failure(self):
        def run(_icon):
            raise RuntimeError("no tray host on this desktop")

        mods, _ = fake_libs(run=run)
        with mock.patch.dict(sys.modules, mods):
            tray = vidora_tray.Tray()
            self.assertTrue(tray.start())
            tray._thread.join(2)
            self.assertEqual(tray.poll(), [vidora_tray.FAILED])
            self.assertIn("no tray host", tray.error)

    def test_a_normal_stop_does_not_report_failure(self):
        mods, _ = fake_libs()
        with mock.patch.dict(sys.modules, mods):
            tray = vidora_tray.Tray()
            tray.start()
            tray.stop()
            tray._thread.join(2)
            self.assertEqual(tray.poll(), [])


if __name__ == "__main__":
    unittest.main()
