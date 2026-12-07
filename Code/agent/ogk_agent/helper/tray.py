"""Tray icon (NT1): always visible while the helper runs, no exit item."""

from __future__ import annotations

import logging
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


class Tray:
    """pystray icon running its own message loop thread."""

    def __init__(self) -> None:
        import pystray

        self._text = format_status(None, None)
        self._lock = threading.Lock()
        self._icon = pystray.Icon(
            "ogk",
            make_icon_image(),
            self._text,
            menu=pystray.Menu(
                pystray.MenuItem(lambda _item: self._text, None, enabled=False),
            ),
        )

    def start(self, on_ready: Callable[[], None]) -> None:
        """Show the icon; ``on_ready`` runs (on a pystray thread) once it is visible."""

        def setup(icon) -> None:
            icon.visible = True
            on_ready()

        self._icon.run_detached(setup)

    def set_tooltip(self, text: str) -> None:
        with self._lock:
            if text == self._text:
                return
            self._text = text
            try:
                self._icon.title = text
                self._icon.update_menu()
            except Exception:  # noqa: BLE001 - tray glitches must not kill the helper
                log.exception("tray tooltip update failed")

    def notify(self, text: str) -> None:
        try:
            self._icon.notify(text, _TITLE)
        except Exception:  # noqa: BLE001
            log.exception("tray notification failed")

    def stop(self) -> None:
        try:
            self._icon.stop()
        except Exception:  # noqa: BLE001
            log.exception("tray stop failed")
