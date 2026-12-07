"""Trusted clock: immune to wall-clock changes once anchored."""
from __future__ import annotations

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
    def __init__(self, clock: Clock, boot_id: str, anchor: ClockAnchor | None):
        self._clock = clock
        self._boot_id = boot_id
        mono = clock.monotonic()
        wall = clock.wall()
        self._offset = (wall - _EPOCH).total_seconds() - mono
        self.has_server_sync = False
        if anchor is not None and anchor.boot_id == boot_id and mono >= anchor.monotonic_at_sync:
            self._server_time = anchor.server_time
            self._mono_at_sync = anchor.monotonic_at_sync
            self._last_trusted = anchor.last_trusted_now
            self.has_server_sync = True
        else:
            base = wall
            if anchor is not None:
                base = max(wall, anchor.last_trusted_now)
            self._server_time = base
            self._mono_at_sync = mono
            self._last_trusted = base

    def now(self) -> datetime:
        t = self._server_time + timedelta(seconds=self._clock.monotonic() - self._mono_at_sync)
        if t > self._last_trusted:
            self._last_trusted = t
        return t

    def local_now(self) -> datetime:
        return self.now().astimezone(LOCAL_TZ)

    def sync(self, server_time: datetime) -> None:
        self._server_time = server_time
        self._mono_at_sync = self._clock.monotonic()
        self._last_trusted = server_time
        self.has_server_sync = True

    def anchor(self) -> ClockAnchor:
        return ClockAnchor(self._server_time, self._mono_at_sync, self._boot_id, self.now())

    def check_wall_jump(self) -> bool:
        offset = (self._clock.wall() - _EPOCH).total_seconds() - self._clock.monotonic()
        jumped = abs(offset - self._offset) > JUMP_THRESHOLD_SEC
        if jumped:
            self._offset = offset
        return jumped


_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
