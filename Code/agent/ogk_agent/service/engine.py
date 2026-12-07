"""The 1-second engine: ties the pure core, the local store and the helper pipe together.

The engine never sleeps and never touches the OS directly: the service loop calls
``tick()`` once per second, and OS access goes through ``SessionSource``/``HelperLink``.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from typing import Protocol

from ogk_shared.enums import EventType
from ogk_shared.policy_schema import PolicyRules

from ogk_agent.core.clock import LOCAL_TZ, Clock, TrustedClock
from ogk_agent.core.enforcer import Decision, Enforcer, Inputs, Mode
from ogk_agent.core.supervisor import HelperHealth
from ogk_agent.core.usage import HELPER_STALE_SEC, AppTracker, EventDraft, counts
from ogk_agent.ipc.protocol import encode
from ogk_agent.store.repo import Store

log = logging.getLogger(__name__)

MAX_DT_SEC = 5.0
LAUNCH_MIN_INTERVAL_SEC = 10.0
LOCK_ACK_TIMEOUT_SEC = 5.0
ANCHOR_SAVE_SEC = 30.0


@dataclass
class SessionInfo:
    session_id: int
    locked: bool


class SessionSource(Protocol):
    def child_session(self) -> SessionInfo | None:
        """The console session of the managed ``windows_user``, if any."""

    def launch_helper(self, session_id: int) -> None: ...

    def disconnect(self, session_id: int) -> None: ...


class HelperLink(Protocol):
    """The subset of ``PipeServer`` the engine uses."""

    def send(self, msg: bytes) -> None: ...

    def latest_report(self) -> tuple[int, str | None, float] | None: ...

    @property
    def hello_received_at(self) -> float | None: ...

    @property
    def lock_ack_at(self) -> float | None: ...


class AgentEngine:
    def __init__(
        self,
        store: Store,
        tclock: TrustedClock,
        clock: Clock,
        sessions: SessionSource,
        link: HelperLink,
    ):
        self._store = store
        self._tclock = tclock
        self._clock = clock
        self._sessions = sessions
        self._link = link

        mono = clock.monotonic()
        self._prev_mono = mono
        self._anchor_saved_mono = mono
        self._today = tclock.local_now().date()
        self._enforcer = Enforcer(store.load_warnings(self._today))
        self._health = HelperHealth()

        self._last_hello: float | None = None
        self._hello_seen = False
        self._last_launch: float | None = None
        self._first_tick = True
        self._prev_session_id: int | None = None
        self._last: Decision | None = None
        self._lock_started: float | None = None
        self._disconnected = False
        self._policy_version: int | None = None
        self._rules: PolicyRules | None = None

        # A previous run died with an app session open: close it exactly once.
        leftover = store.get_app_session()
        if leftover is not None:
            for draft in AppTracker(leftover).close(tclock.now()):
                self._emit(draft)
            store.set_app_session(None)
        self._tracker = AppTracker(None)

    # ---- public ---------------------------------------------------------

    def tick(self) -> Decision:
        store, link = self._store, self._link
        mono = self._clock.monotonic()
        dt = min(max(mono - self._prev_mono, 0.0), MAX_DT_SEC)
        self._prev_mono = mono

        if self._tclock.check_wall_jump():
            self._emit_now(EventType.quota_warning, "clock_changed")
        now_utc = self._tclock.now()
        now_local = now_utc.astimezone(LOCAL_TZ)
        today = now_local.date()
        if today != self._today:
            self._today = today
            self._enforcer.warnings_sent |= store.load_warnings(today)

        # Helper liveness.
        hello = link.hello_received_at
        if hello is not None and hello != self._last_hello:
            self._last_hello = hello
            self._hello_seen = True
            self._health.on_hello(mono)
        report = link.latest_report()
        report_age = None if report is None else mono - report[2]
        fresh = report_age is not None and report_age <= HELPER_STALE_SEC
        contact = max(hello or float("-inf"), report[2] if report else float("-inf"))
        alive = hello is not None and mono - contact <= HELPER_STALE_SEC

        info = self._sessions.child_session()
        sid = None if info is None else info.session_id
        just_started = info is not None and (self._first_tick or sid != self._prev_session_id)
        self._first_tick = False
        self._prev_session_id = sid

        if info is None:
            self._close_app()
            self._lock_started = None
            self._maybe_save_anchor(mono)
            return Decision(Mode.NOT_ENFORCING, None, None, None, None, False)

        if not alive:
            self._maybe_launch(info.session_id, mono)

        # Count usage (by monotonic dt) before deciding.
        locked_mode = self._last is not None and self._last.mode == Mode.LOCKED
        idle = report[0] if fresh else None
        counting = counts(not info.locked, locked_mode, idle, report_age)
        if counting and dt > 0:
            self._add_used(now_local, dt)
        fg = report[1] if fresh else None
        drafts = self._tracker.tick(counting, fg, now_utc, dt)
        for draft in drafts:
            self._emit(draft)
        if drafts or self._tracker.current is not None:
            store.set_app_session(self._tracker.current)

        # Decide.
        stored = store.get_policy()
        rules = self._load_rules(stored)
        usage = store.get_usage(today)
        device = store.get_device()
        can_enforce = (
            device is not None
            and device.state == "enrolled"
            and self._health.tray_ok(mono)
            and self._hello_seen
        )
        d = self._enforcer.step(Inputs(
            now_local=now_local,
            rules=rules,
            used_sec=int(usage.used_sec),
            bonus_sec=usage.bonus_sec,
            override_until=usage.override_until,
            remote_lock=store.get_state("remote_lock") == "1",
            last_sync_at=_parse_dt(store.get_state("last_successful_sync_at")),
            can_enforce=can_enforce,
            session_just_started=just_started,
        ))
        self._last = d

        if d.warn_minutes is not None:
            link.send(encode("warn", minutes=d.warn_minutes))
            self._emit_now(EventType.quota_warning, f"{d.warn_minutes}m")
            # Persist every threshold crossed, including larger ones passed silently,
            # so a restart does not re-send e.g. "10m" with 4 minutes left.
            for day, minutes in sorted(self._enforcer.warnings_sent):
                if day == today:
                    store.add_warning(today, minutes)
        if d.newly_locked:
            self._emit_now(EventType.locked, d.reason.value)

        link.send(encode(
            "state",
            mode=d.mode.value,
            remaining_sec=d.seconds_to_lock,
            lock_reason=None if d.reason is None else d.reason.value,
            policy_version=None if stored is None else stored.version,
            next_allowed_at=None if d.next_allowed_at is None else d.next_allowed_at.isoformat(),
        ))

        self._check_lock_ack(d, just_started, info.session_id, mono)
        self._maybe_save_anchor(mono)
        return d

    def shutdown(self) -> None:
        self._close_app()
        self._store.save_anchor(self._tclock.anchor())
        self._link.send(encode("shutdown"))

    def status(self) -> str:
        if not self._health.tray_ok(self._clock.monotonic()):
            return "tray_unavailable"
        if self._last is not None and self._last.mode == Mode.LOCKED:
            return "locked"
        if self._last is not None and self._last.mode == Mode.NOT_ENFORCING:
            return "not_enforcing"
        return "ok"

    # ---- internals ------------------------------------------------------

    def _maybe_launch(self, session_id: int, mono: float) -> None:
        health = self._health
        if not (health.tray_ok(mono) or health.should_retry(mono)):
            return
        if self._last_launch is not None and mono - self._last_launch < LAUNCH_MIN_INTERVAL_SEC:
            return
        self._sessions.launch_helper(session_id)
        health.on_launch(mono)
        self._last_launch = mono

    def _add_used(self, now_local: datetime, dt: float) -> None:
        midnight = datetime.combine(now_local.date(), time(0), tzinfo=LOCAL_TZ)
        after = (now_local - midnight).total_seconds()
        if after < dt:
            before = dt - after
            self._store.add_used(now_local.date() - timedelta(days=1), before)
            if after > 0:
                self._store.add_used(now_local.date(), after)
        else:
            self._store.add_used(now_local.date(), dt)

    def _check_lock_ack(self, d: Decision, just_started: bool, sid: int, mono: float) -> None:
        if d.mode != Mode.LOCKED:
            self._lock_started = None
            return
        if d.newly_locked or just_started or self._lock_started is None:
            self._lock_started = mono
            self._disconnected = False
        if self._disconnected or mono - self._lock_started < LOCK_ACK_TIMEOUT_SEC:
            return
        ack = self._link.lock_ack_at
        if ack is None or ack < self._lock_started:
            log.warning("no lock_shown ack within %ss: disconnecting session %s",
                        LOCK_ACK_TIMEOUT_SEC, sid)
            self._sessions.disconnect(sid)
            self._disconnected = True

    def _load_rules(self, stored) -> PolicyRules | None:
        if stored is None:
            self._policy_version, self._rules = None, None
            return None
        if stored.version != self._policy_version:
            self._policy_version = stored.version
            try:
                self._rules = PolicyRules.model_validate_json(stored.rules_json)
            except ValueError:
                log.error("stored policy v%s does not parse; not enforcing", stored.version)
                self._rules = None
        return self._rules

    def _close_app(self) -> None:
        drafts = self._tracker.close(self._tclock.now())
        for draft in drafts:
            self._emit(draft)
        if drafts:
            self._store.set_app_session(None)

    def _maybe_save_anchor(self, mono: float) -> None:
        if mono - self._anchor_saved_mono >= ANCHOR_SAVE_SEC:
            self._store.save_anchor(self._tclock.anchor())
            self._anchor_saved_mono = mono

    def _emit_now(self, typ: EventType, subject: str) -> None:
        self._emit(EventDraft(typ, self._tclock.now(), subject))

    def _emit(self, draft: EventDraft) -> None:
        device = self._store.get_device()
        if device is None:
            log.info("not enrolled: dropping %s event", draft.type.value)
            return
        policy = self._store.get_policy()
        self._store.enqueue(draft, device.device_id, None if policy is None else policy.policy_id)


def _parse_dt(s: str | None) -> datetime | None:
    if not s:
        return None
    return datetime.fromisoformat(s).astimezone(timezone.utc)
