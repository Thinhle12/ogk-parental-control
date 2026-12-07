"""Executable name of the foreground window's process (Windows only).

NT2: only the exe file name is read; window titles are never read.
"""

from __future__ import annotations


def foreground_exe() -> str | None:
    import psutil
    import pywintypes
    import win32gui
    import win32process

    try:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd:
            return None
        _tid, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid <= 0:
            return None
        return psutil.Process(pid).name() or None
    except (psutil.Error, pywintypes.error, OSError):
        return None
