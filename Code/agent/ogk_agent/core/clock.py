"""Trusted clock: immune to wall-clock changes once anchored."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Protocol
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("Asia/Ho_Chi_Minh")
JUMP_THRESHOLD_SEC = 120.0


class Clock(Protocol):
    def monotonic(self) -> float: ...

    def wall(self) -> datetime: ...


class SystemClock:
    def monotonic(self) -> float:
        return time.monotonic()

    def wall(self) -> datetime:
        return datetime.now(timezone.utc)


@dataclass
class ClockAnchor:
    server_time: datetime
    monotonic_at_sync: float
    boot_id: str
    last_trusted_now: datetime


class TrustedClock:
    """Thread-safe: ``sync()`` runs on the sync thread while the tick thread calls
    ``now()``. The (server_time, monotonic_at_sync) pair is one immutable tuple that
    is swapped atomically, and the mutable fields are guarded by a lock."""

    def __init__(self, clock: Clock, boot_id: str, anchor: ClockAnchor | None):
        self._clock = clock
        self._lock = threading.Lock()
        self._boot_id = boot_id
        mono = clock.monotonic()
        wall = clock.wall()
        self._offset = (wall - _EPOCH).total_seconds() - mono
        self.has_server_sync = False
        if anchor is not None and anchor.boot_id == boot_id and mono >= anchor.monotonic_at_sync:
            self._base = (anchor.server_time, anchor.monotonic_at_sync)
            self._last_trusted = anchor.last_trusted_now
            self.has_server_sync = True
        else:
            base = wall
            if anchor is not None:
                base = max(wall, anchor.last_trusted_now)
            self._base = (base, mono)
            self._last_trusted = base

    def now(self) -> datetime:
        server_time, mono_at_sync = self._base  # one consistent snapshot
        t = server_time + timedelta(seconds=self._clock.monotonic() - mono_at_sync)
        with self._lock:
            if self._base[1] == mono_at_sync and t > self._last_trusted:
                self._last_trusted = t
        return t

    def local_now(self) -> datetime:
        return self.now().astimezone(LOCAL_TZ)

    def sync(self, server_time: datetime) -> None:
        mono = self._clock.monotonic()
        with self._lock:
            self._base = (server_time, mono)
            self._last_trusted = server_time
            self.has_server_sync = True

    def anchor(self) -> ClockAnchor:
        server_time, mono_at_sync = self._base
        return ClockAnchor(server_time, mono_at_sync, self._boot_id, self.now())

    def check_wall_jump(self) -> bool:
        offset = (self._clock.wall() - _EPOCH).total_seconds() - self._clock.monotonic()
        with self._lock:
            jumped = abs(offset - self._offset) > JUMP_THRESHOLD_SEC
            if jumped:
                self._offset = offset
        return jumped


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
