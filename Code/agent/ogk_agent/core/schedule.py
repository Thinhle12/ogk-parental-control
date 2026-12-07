"""Weekly schedule: 7 days (Mon=0) x 48 half-hour slots; True = allowed."""
from __future__ import annotations

from datetime import datetime, timedelta

from ogk_agent.core.clock import LOCAL_TZ

Schedule = list[list[bool]]


def _to_local(local: datetime) -> datetime:
    return local.astimezone(LOCAL_TZ)


def slot_of(local: datetime) -> tuple[int, int]:
    local = _to_local(local)
    return local.weekday(), local.hour * 2 + (1 if local.minute >= 30 else 0)


def is_allowed(schedule: Schedule, local: datetime) -> bool:
    d, s = slot_of(local)
    return schedule[d][s]


def _slot_start(local: datetime) -> datetime:
    local = _to_local(local)
    return local.replace(minute=0 if local.minute < 30 else 30, second=0, microsecond=0)


def _scan(schedule: Schedule, local: datetime, want_allowed: bool) -> datetime | None:
    local = _to_local(local)
    start = _slot_start(local)
    for i in range(1, 7 * 48 + 1):
        # Naive wall-clock arithmetic is safe: Asia/Ho_Chi_Minh has no DST.
        cand = start + timedelta(minutes=30 * i)
        if is_allowed(schedule, cand) == want_allowed:
            return cand
    return None


def next_block_start(schedule: Schedule, local: datetime) -> datetime | None:
    if not is_allowed(schedule, local):
        return local
    return _scan(schedule, local, False)


def next_allowed_start(schedule: Schedule, local: datetime) -> datetime | None:
    if is_allowed(schedule, local):
        return local
    return _scan(schedule, local, True)
