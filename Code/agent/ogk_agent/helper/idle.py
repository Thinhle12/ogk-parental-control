"""Seconds since the last keyboard/mouse input in this session (Windows only)."""

from __future__ import annotations


def idle_seconds() -> int:
    import win32api

    # Both are 32-bit tick counts that wrap every ~49.7 days.
    elapsed_ms = (win32api.GetTickCount() - win32api.GetLastInputInfo()) & 0xFFFFFFFF
    return elapsed_ms // 1000
