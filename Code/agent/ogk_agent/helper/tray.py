"""Tray icon (NT1): always visible while the helper runs, no exit item."""

from __future__ import annotations

import logging
import queue
import threading
from collections.abc import Callable

from PIL import Image, ImageDraw

log = logging.getLogger(__name__)

STARTUP_TOAST = "OGK đang hỗ trợ bạn quản lý thời gian dùng máy"
_TITLE = "OGK"


def format_status(mode: str | None, remaining_sec: int | None) -> str:
    """Tooltip / menu text for the current state."""
    if mode == "locked":
        return "OGK — đang khóa"
    if remaining_sec is None:
        return "OGK — không giới hạn"
    total_min = max(0, int(remaining_sec)) // 60
    return f"OGK — còn lại: {total_min // 60:02d}:{total_min % 60:02d}"


def make_icon_image(size: int = 64) -> Image.Image:
    """A simple generated icon: green disc with a white clock hand."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    pad = size // 16
    draw.ellipse((pad, pad, size - pad, size - pad), fill=(34, 139, 87, 255))
    c = size // 2
    w = max(2, size // 12)
    draw.line((c, c, c, size // 5), fill=(255, 255, 255, 255), width=w)
    draw.line((c, c, size - size // 4, c), fill=(255, 255, 255, 255), width=w)
    return img


OPEN_TODAY_LABEL = "Hôm nay em đã dùng gì"


class Tray:
    """pystray icon running its own message loop thread.

    ``set_tooltip`` / ``notify`` only queue work for a small daemon thread, so a slow
    or hung Explorer (Shell_NotifyIcon) can never stall the caller (the Tk thread).
    """

    _STOP = object()

    def __init__(self, icon=None, on_open_today: Callable[[], None] | None = None) -> None:
        """``icon``: a ready pystray-like icon (tests); default builds the real one."""
        self._text = format_status(None, None)
        self._on_open_today = on_open_today
        self._icon = icon if icon is not None else self._make_icon()
        self._jobs: queue.Queue = queue.Queue()
        self._worker = threading.Thread(target=self._work, name="ogk-tray-calls",
                                        daemon=True)
        self._worker.start()

    def _open_today(self) -> None:
        if self._on_open_today is not None:
            self._on_open_today()

    def _make_icon(self):
        import pystray

        return pystray.Icon(
            "ogk",
            make_icon_image(),
            self._text,
            menu=pystray.Menu(
                pystray.MenuItem(lambda _item: self._text, None, enabled=False),
                pystray.MenuItem(OPEN_TODAY_LABEL, lambda _icon, _item: self._open_today()),
            ),
        )

    def start(self, on_ready: Callable[[], None]) -> None:
        """Show the icon; ``on_ready`` runs (on a pystray thread) once it is visible."""

        def setup(icon) -> None:
            icon.visible = True
            on_ready()

        self._icon.run_detached(setup)

    def set_tooltip(self, text: str) -> None:
        self._jobs.put(("tooltip", text))

    def notify(self, text: str) -> None:
        self._jobs.put(("notify", text))

    def stop(self) -> None:
        self._jobs.put(self._STOP)
        self._icon.stop()

    def _work(self) -> None:
        while True:
            job = self._jobs.get()
            if job is self._STOP:
                return
            kind, text = job
            try:
                if kind == "notify":
                    self._icon.notify(text, _TITLE)
                elif text != self._text:
                    self._text = text  # read by the menu item callback
                    self._icon.title = text
                    self._icon.update_menu()
            except Exception:  # noqa: BLE001 - tray glitches must not kill the helper
                log.exception("tray %s failed", kind)
