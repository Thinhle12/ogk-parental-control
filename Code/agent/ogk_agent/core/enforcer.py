"""Enforcement state machine: allowed / warning / grace / locked / not_enforcing."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import StrEnum

from ogk_agent.core.clock import LOCAL_TZ
from ogk_agent.core.quota import daily_limit_sec, remaining_sec
from ogk_agent.core.schedule import next_allowed_start, next_block_start
from ogk_shared.policy_schema import PolicyRules

GRACE_SEC = 60
WARNING_SEC = 600
WARN_THRESHOLDS = ((600, 10), (300, 5), (60, 1))  # (seconds_to_lock, minutes)


class Mode(StrEnum):
    ALLOWED = "allowed"
    WARNING = "warning"
    GRACE = "grace"
    LOCKED = "locked"
    NOT_ENFORCING = "not_enforcing"


class LockReason(StrEnum):
    QUOTA = "quota"
    SCHEDULE = "schedule"
    REMOTE = "remote"
    OFFLINE = "offline"


@dataclass
class Inputs:
    now_local: datetime
    rules: PolicyRules | None
    used_sec: int
    bonus_sec: int
    override_until: datetime | None
    remote_lock: bool
    last_sync_at: datetime | None  # aware UTC; None = never synced (no fallback)
    can_enforce: bool
    session_just_started: bool


@dataclass
class Decision:
    mode: Mode
    reason: LockReason | None
    seconds_to_lock: int | None
    warn_minutes: int | None
    next_allowed_at: datetime | None
    newly_locked: bool


def _next_midnight(local: datetime) -> datetime:
    return datetime.combine(local.date() + timedelta(days=1), time(0), tzinfo=LOCAL_TZ)


class Enforcer:
    def __init__(self, warnings_sent: set[tuple[date, int]]):
        self.warnings_sent = warnings_sent
        # Last *enforcing* mode. NOT_ENFORCING steps caused by can_enforce=False
        # (helper killed/restarting) or offline fail_open do not overwrite it, so
        # an existing lock survives the gap. rules=None resets it (new policy).
        self._prev = Mode.NOT_ENFORCING
        self._prev_date: date | None = None
        self._in_gap = False
        self._grace_end: datetime | None = None

    def _reset_memory(self) -> None:
        self._prev = Mode.NOT_ENFORCING
        self._prev_date = None
        self._grace_end = None

    def step(self, inp: Inputs) -> Decision:
        today = inp.now_local.astimezone(LOCAL_TZ).date()
        if inp.rules is None:
            self._reset_memory()
        elif self._in_gap and self._prev_date is not None and self._prev_date != today:
            # Memory kept across a not-enforcing gap is valid for its own local day only.
            self._reset_memory()
        d = self._decide(inp)
        if d.mode == Mode.NOT_ENFORCING:
            self._in_gap = True
            return d
        d.newly_locked = d.mode == Mode.LOCKED and self._prev != Mode.LOCKED
        self._prev = d.mode
        self._prev_date = today
        self._in_gap = False
        return d

    def _decide(self, inp: Inputs) -> Decision:
        now = inp.now_local.astimezone(LOCAL_TZ)
        r = inp.rules
        if not inp.can_enforce or r is None:
            return Decision(Mode.NOT_ENFORCING, None, None, None, None, False)

        if inp.last_sync_at is not None and now - inp.last_sync_at > timedelta(
            days=r.offline_fallback_after_days
        ):
            if r.offline_fallback == "fail_open":
                return Decision(Mode.NOT_ENFORCING, None, None, None, None, False)
            self._grace_end = None
            return Decision(Mode.LOCKED, LockReason.OFFLINE, None, None, None, False)

        if inp.remote_lock:
            self._grace_end = None
            return Decision(Mode.LOCKED, LockReason.REMOTE, None, None, None, False)

        if inp.override_until is not None and now < inp.override_until:
            self._grace_end = None
            # Time left before the parent's unlock ends (shown as the child's countdown).
            left = int((inp.override_until - now).total_seconds())
            return Decision(Mode.ALLOWED, None, left, None, None, False)

        # Earliest lock instant today: quota exhaustion vs next blocked slot.
        today = now.date()
        limit = daily_limit_sec(r.daily_quota, today, inp.bonus_sec)
        quota_at: datetime | None = now + timedelta(seconds=remaining_sec(limit, inp.used_sec))
        if quota_at >= _next_midnight(now):
            quota_at = None  # a new day (fresh quota) starts before it runs out
        sched_at = next_block_start(r.weekly_schedule, now)
        if quota_at is None and sched_at is None:
            self._grace_end = None
            return Decision(Mode.ALLOWED, None, None, None, None, False)
        if sched_at is None or (quota_at is not None and quota_at <= sched_at):
            lock_at, reason = quota_at, LockReason.QUOTA
        else:
            lock_at, reason = sched_at, LockReason.SCHEDULE

        if lock_at <= now:
            if inp.session_just_started:
                return self._locked(r, now, reason)
            if self._grace_end is not None:
                if now >= self._grace_end:
                    return self._locked(r, now, reason)
                lock_at = self._grace_end
            elif self._prev in (Mode.LOCKED, Mode.GRACE):
                return self._locked(r, now, reason)
            else:
                # New policy / reduced quota while in use: forced 60 s grace.
                self._grace_end = now + timedelta(seconds=GRACE_SEC)
                lock_at = self._grace_end
        else:
            self._grace_end = None

        secs = int((lock_at - now).total_seconds())
        if secs <= GRACE_SEC:
            mode = Mode.GRACE
        elif secs <= WARNING_SEC:
            mode = Mode.WARNING
        else:
            return Decision(Mode.ALLOWED, None, secs, None, None, False)
        return Decision(mode, reason, secs, self._warn(today, secs), None, False)

    def _locked(self, r: PolicyRules, now: datetime, reason: LockReason) -> Decision:
        self._grace_end = None
        if reason == LockReason.QUOTA:
            nxt = next_allowed_start(r.weekly_schedule, _next_midnight(now))
        else:
            nxt = next_allowed_start(r.weekly_schedule, now)
        return Decision(Mode.LOCKED, reason, None, None, nxt, False)

    def _warn(self, today: date, secs: int) -> int | None:
        emit = None
        for threshold, minutes in WARN_THRESHOLDS:
            if secs <= threshold and (today, minutes) not in self.warnings_sent:
                self.warnings_sent.add((today, minutes))
                emit = minutes  # thresholds descend, so the last one is the smallest
        return emit
