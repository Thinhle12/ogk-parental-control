"""Usage-time counting rules and foreground app tracking (pure logic)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ogk_shared.enums import EventType

IDLE_LIMIT_SEC = 300
HELPER_STALE_SEC = 15
MAX_SUBJECT_LEN = 253


def counts(
    session_unlocked: bool,
    locked_mode: bool,
    idle_sec: int | None,
    report_age_sec: float | None,
) -> bool:
    if not session_unlocked or locked_mode:
        return False
    if report_age_sec is None or report_age_sec > HELPER_STALE_SEC:
        return True
    if idle_sec is None:
        return True
    return idle_sec < IDLE_LIMIT_SEC


@dataclass
class EventDraft:
    type: EventType
    ts: datetime
    subject: str
    duration_sec: int | None = None


@dataclass
class AppSession:
    fg_process: str
    started_ts: datetime
    active_sec: float


# OGK's own windows (tray, "Hôm nay em đã dùng gì", lock screen) are not something the child chose to
# use: they never appear in the app statistics. The time still counts toward the daily quota.
OWN_PROCESSES = frozenset({"ogk-helper.exe", "ogk-agent.exe"})


def normalize_process(name: str | None) -> str | None:
    if not name:
        return None
    base = name.replace("\\", "/").rsplit("/", 1)[-1].lower()[:MAX_SUBJECT_LEN]
    return base or None


class AppTracker:
    def __init__(self, current: AppSession | None):
        self.current = current

    def _stop(self, now_utc: datetime) -> EventDraft:
        cur = self.current
        self.current = None
        return EventDraft(
            EventType.app_stop, now_utc, cur.fg_process, round(cur.active_sec)
        )

    def tick(
        self,
        counting: bool,
        fg_process: str | None,
        now_utc: datetime,
        dt_sec: float,
    ) -> list[EventDraft]:
        name = normalize_process(fg_process) if counting else None
        if name in OWN_PROCESSES:
            name = None
        out: list[EventDraft] = []
        if name is None:
            if self.current is not None:
                out.append(self._stop(now_utc))
            return out
        if self.current is not None and self.current.fg_process == name:
            self.current.active_sec += dt_sec
            return out
        if self.current is not None:
            out.append(self._stop(now_utc))
        self.current = AppSession(name, now_utc, dt_sec)
        out.append(EventDraft(EventType.app_start, now_utc, name))
        return out

    def close(self, now_utc: datetime) -> list[EventDraft]:
        if self.current is None:
            return []
        return [self._stop(now_utc)]
