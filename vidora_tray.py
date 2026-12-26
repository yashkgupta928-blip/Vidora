"""Optional system-tray support for Vidora.

pystray and Pillow are not required. Vidora imports this module without them and only looks for
them when you ask for the tray. The tray icon runs on its own thread, and Tk is not thread-safe,
so the menu callbacks here only put a word on a queue. The app's timer reads the queue with
poll() and does the window work on the main thread.
"""

from __future__ import annotations

import os
import queue
import threading
from typing import Mapping, Optional

INSTALL_HINT = "sudo apt install python3-pystray python3-pil   (or: python3 -m pip install --user pystray pillow)"

OPEN = "open"
QUIT = "quit"
FAILED = "failed"


def _import_libs():
    """Return (pystray, Image, ImageDraw) or None. pystray can fail with more than ImportError
    when no tray backend exists, so any exception counts as 'not available'."""
    try:
        import pystray
        from PIL import Image, ImageDraw
    except Exception:  # noqa: BLE001
        return None
    return pystray, Image, ImageDraw


class Tray:
    def __init__(self, title: str = "Vidora", icon_path: str = "", palette: Optional[Mapping[str, str]] = None):
        self.title = title
        self.icon_path = icon_path
        self.palette = dict(palette or {})
        self.events: "queue.Queue[str]" = queue.Queue()
        self._icon = None
        self._thread: Optional[threading.Thread] = None
        self.running = False
        self.error = ""

    @staticmethod
    def available() -> bool:
        return _import_libs() is not None

    def _image(self, Image, ImageDraw):
        if self.icon_path and os.path.exists(self.icon_path):
            try:
                return Image.open(self.icon_path).convert("RGBA").resize((64, 64))
            except Exception:  # noqa: BLE001
                pass
        image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((4, 4, 60, 60), radius=14, fill=self.palette.get("accent", "#2563eb"))
        draw.polygon([(22, 20), (22, 44), (46, 32)], fill=self.palette.get("bg", "#ffffff"))
        return image

    def start(self) -> bool:
        """Show the icon. Returns False, with .error set, if the libraries are missing."""
        libs = _import_libs()
        if libs is None:
            self.error = "pystray and Pillow are not installed"
            return False
        pystray, Image, ImageDraw = libs
        menu = pystray.Menu(
            pystray.MenuItem("Open Vidora", lambda *_: self.events.put(OPEN), default=True),
            pystray.MenuItem("Quit", lambda *_: self.events.put(QUIT)),
        )
        try:
            self._icon = pystray.Icon("vidora", self._image(Image, ImageDraw), self.title, menu)
        except Exception as exc:  # noqa: BLE001
            self.error = str(exc)
            return False
        self.running = True
        self._thread = threading.Thread(target=self._run, name="vidora-tray", daemon=True)
        self._thread.start()
        return True

    def _run(self) -> None:
        try:
            self._icon.run()
        except Exception as exc:  # noqa: BLE001 - e.g. a desktop with no tray host
            self.error = str(exc) or exc.__class__.__name__
            if self.running:
                self.events.put(FAILED)
        finally:
            self.running = False

    def poll(self) -> list[str]:
        out = []
        while True:
            try:
                out.append(self.events.get_nowait())
            except queue.Empty:
                return out

    def stop(self) -> None:
        was_running, self.running = self.running, False
        icon, self._icon = self._icon, None
        if icon is not None and was_running:
            try:
                icon.stop()
            except Exception:  # noqa: BLE001
                pass
