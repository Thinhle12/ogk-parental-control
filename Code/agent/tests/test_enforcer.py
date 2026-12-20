from datetime import date, datetime, timedelta, timezone

from ogk_agent.core.clock import LOCAL_TZ
from ogk_agent.core.enforcer import Decision, Enforcer, Inputs, LockReason, Mode
from ogk_shared.policy_schema import DailyQuota, PolicyRules

# 2026-12-07 is a Monday
MON = date(2026, 12, 7)


def L(h, mi=0, s=0, d=MON):
    return datetime(d.year, d.month, d.day, h, mi, s, tzinfo=LOCAL_TZ)


def grid(v=True):
    return [[v] * 48 for _ in range(7)]


def rules(weekday=1440, weekend=1440, schedule=None, fallback="fail_open", after_days=3):
    return PolicyRules(
        daily_quota=DailyQuota(weekday_minutes=weekday, weekend_minutes=weekend),
        weekly_schedule=schedule if schedule is not None else grid(True),
        app_rules=[],
        domain_rules=[],
        offline_fallback=fallback,
        offline_fallback_after_days=after_days,
    )


def blocked_from(h, mi=0, day=0):
    """Schedule allowed everywhere except `day` from slot (h, mi) to end of that day."""
    g = grid(True)
    for s in range(h * 2 + (1 if mi >= 30 else 0), 48):
        g[day][s] = False
    return g


def inp(now, r, used=0, bonus=0, override_until=None, remote=False,
        last_sync=None, can_enforce=True, just_started=False):
    return Inputs(
        now_local=now, rules=r, used_sec=used, bonus_sec=bonus,
        override_until=override_until, remote_lock=remote,
        last_sync_at=last_sync, can_enforce=can_enforce,
        session_just_started=just_started,
    )


def run(enf, start, r, seconds, used0=0, **kw):
    """Step once per second for `seconds+1` steps; used grows with time."""
    out = []
    for t in range(seconds + 1):
        out.append(enf.step(inp(start + timedelta(seconds=t), r, used=used0 + t, **kw)))
    return out


def test_quota_3_minutes_locks_on_time():
    enf = Enforcer(set())
    ds = run(enf, L(10), rules(weekday=3), 200)
    assert ds[119].mode == Mode.WARNING
    assert ds[120].mode == Mode.GRACE
    assert ds[179].mode == Mode.GRACE
    assert ds[180].mode == Mode.LOCKED
    assert ds[180].reason == LockReason.QUOTA
    assert ds[180].newly_locked is True
    assert ds[181].newly_locked is False
    assert ds[181].mode == Mode.LOCKED
    assert [t for t, d in enumerate(ds) if d.newly_locked] == [180]
    assert ds[100].seconds_to_lock == 80
    assert ds[180].seconds_to_lock is None
    # next allowed = midnight of next day
    assert ds[180].next_allowed_at == L(0, d=date(2026, 12, 8))


def test_warnings_10_5_1_each_once():
    enf = Enforcer(set())
    ds = run(enf, L(10), rules(weekday=15), 900)
    warns = [(t, d.warn_minutes) for t, d in enumerate(ds) if d.warn_minutes]
    assert warns == [(300, 10), (600, 5), (840, 1)]
    assert ds[0].mode == Mode.ALLOWED
    assert ds[300].mode == Mode.WARNING
    assert ds[300].reason == LockReason.QUOTA
    assert enf.warnings_sent >= {(MON, 10), (MON, 5), (MON, 1)}


def test_warnings_not_resent_from_loaded_set():
    enf = Enforcer({(MON, 10)})
    ds = run(enf, L(10), rules(weekday=15), 900)
    warns = [d.warn_minutes for d in ds if d.warn_minutes]
    assert warns == [5, 1]


def test_schedule_block_locked_at_slot_start():
    enf = Enforcer(set())
    r = rules(schedule=blocked_from(20))
    start = L(19, 45)
    ds = run(enf, start, r, 16 * 60)
    by = {start + timedelta(seconds=t): d for t, d in enumerate(ds)}
    assert by[L(19, 58, 59)].mode == Mode.WARNING
    assert by[L(19, 59, 0)].mode == Mode.GRACE
    assert by[L(19, 59, 0)].reason == LockReason.SCHEDULE
    assert by[L(19, 59, 59)].mode == Mode.GRACE
    d = by[L(20, 0, 0)]
    assert d.mode == Mode.LOCKED and d.reason == LockReason.SCHEDULE and d.newly_locked
    # Monday blocked till midnight -> next allowed is Tuesday 00:00
    assert d.next_allowed_at == L(0, d=date(2026, 12, 8))
    warns = [(start + timedelta(seconds=t), d.warn_minutes) for t, d in enumerate(ds) if d.warn_minutes]
    assert warns == [(L(19, 50), 10), (L(19, 55), 5), (L(19, 59), 1)]


def test_earliest_of_quota_and_schedule_wins_single_warnings():
    # quota runs out at 19:50 (used 0 at 19:40, 10 minutes quota); block at 20:00
    enf = Enforcer(set())
    r = rules(weekday=10, schedule=blocked_from(20))
    start = L(19, 40)
    ds = run(enf, start, r, 25 * 60)
    by = {start + timedelta(seconds=t): d for t, d in enumerate(ds)}
    assert by[L(19, 40)].reason == LockReason.QUOTA
    assert by[L(19, 40)].warn_minutes == 10
    lock = by[L(19, 50)]
    assert lock.mode == Mode.LOCKED and lock.reason == LockReason.QUOTA and lock.newly_locked
    warns = [d.warn_minutes for d in ds if d.warn_minutes]
    assert warns == [10, 5, 1]  # no second round for the schedule block
    assert sum(1 for d in ds if d.newly_locked) == 1
    # schedule earlier than quota -> schedule
    enf2 = Enforcer(set())
    d2 = enf2.step(inp(L(19, 55), r, used=0))
    assert d2.reason == LockReason.SCHEDULE and d2.seconds_to_lock == 300
    assert d2.warn_minutes == 5  # 10 and 5 crossed at once -> only the smallest
    assert {(MON, 10), (MON, 5)} <= enf2.warnings_sent


def test_tie_and_both_exhausted_reason_quota():
    r = rules(weekday=10, schedule=blocked_from(20))
    d = Enforcer(set()).step(inp(L(19, 50), r, used=0))  # quota ends 20:00 == block start
    assert d.reason == LockReason.QUOTA
    d = Enforcer(set()).step(inp(L(20, 10), r, used=600, just_started=True))
    assert d.mode == Mode.LOCKED and d.reason == LockReason.QUOTA


def test_session_start_in_blocked_slot_locks_immediately():
    enf = Enforcer(set())
    d = enf.step(inp(L(21), rules(schedule=blocked_from(20)), just_started=True))
    assert d.mode == Mode.LOCKED
    assert d.reason == LockReason.SCHEDULE
    assert d.newly_locked is True
    assert d.warn_minutes is None
    d = enf.step(inp(L(21, 0, 1), rules(schedule=blocked_from(20))))
    assert d.mode == Mode.LOCKED and d.newly_locked is False


def test_policy_change_into_violation_gives_60s_grace():
    enf = Enforcer(set())
    d = enf.step(inp(L(21), rules()))
    assert d.mode == Mode.ALLOWED
    r = rules(schedule=blocked_from(20))
    d = enf.step(inp(L(21, 0, 1), r))
    assert d.mode == Mode.GRACE and d.reason == LockReason.SCHEDULE
    assert d.warn_minutes == 1
    assert d.seconds_to_lock == 60
    d = enf.step(inp(L(21, 0, 30), r))
    assert d.mode == Mode.GRACE and d.warn_minutes is None and d.seconds_to_lock == 31
    d = enf.step(inp(L(21, 1, 0), r))
    assert d.mode == Mode.GRACE
    d = enf.step(inp(L(21, 1, 1), r))
    assert d.mode == Mode.LOCKED and d.newly_locked


def test_remote_lock_no_grace():
    enf = Enforcer(set())
    enf.step(inp(L(10), rules()))
    d = enf.step(inp(L(10, 0, 1), rules(), remote=True))
    assert d.mode == Mode.LOCKED and d.reason == LockReason.REMOTE
    assert d.newly_locked and d.next_allowed_at is None and d.warn_minutes is None
    # remote beats override
    d = enf.step(inp(L(10, 0, 2), rules(), remote=True, override_until=L(0, d=date(2026, 12, 8))))
    assert d.mode == Mode.LOCKED and d.reason == LockReason.REMOTE and not d.newly_locked


def test_unlock_override_until_midnight():
    enf = Enforcer(set())
    r = rules(weekday=1, schedule=blocked_from(20))
    d = enf.step(inp(L(21), r, used=600, just_started=True))
    assert d.mode == Mode.LOCKED
    until = L(0, d=date(2026, 12, 8))
    d = enf.step(inp(L(21, 0, 1), r, used=600, override_until=until))
    assert d.mode == Mode.ALLOWED and d.reason is None and d.seconds_to_lock == 3 * 3600 - 1
    d = enf.step(inp(L(23, 59, 59), r, used=600, override_until=until))
    assert d.mode == Mode.ALLOWED


def test_extend_during_grace_cancels_grace():
    enf = Enforcer(set())
    r = rules(weekday=10)
    d = enf.step(inp(L(10), r, used=0))
    # forced grace: quota reduced to below used
    d = enf.step(inp(L(10, 0, 1), r, used=700))
    assert d.mode == Mode.GRACE
    d = enf.step(inp(L(10, 0, 2), r, used=701, bonus=1800))
    assert d.mode == Mode.ALLOWED
    # quota running out again later goes through natural grace, not the old forced deadline
    d = enf.step(inp(L(10, 0, 3), r, used=2400 - 30, bonus=1800))
    assert d.mode == Mode.GRACE and d.seconds_to_lock == 30
    d = enf.step(inp(L(10, 0, 33), r, used=2400, bonus=1800))
    assert d.mode == Mode.LOCKED and d.newly_locked


def test_new_day_releases_quota_lock():
    enf = Enforcer(set())
    r = rules(weekday=15)
    ds = run(enf, L(23, 30), r, 900)
    assert [d.warn_minutes for d in ds if d.warn_minutes] == [10, 5, 1]
    d = enf.step(inp(L(23, 59, 59), r, used=900))
    assert d.mode == Mode.LOCKED and d.reason == LockReason.QUOTA
    tue = date(2026, 12, 8)
    d = enf.step(inp(L(0, 0, 0, d=tue), r, used=0))
    assert d.mode == Mode.ALLOWED and d.reason is None
    ds = run(enf, L(0, 0, 1, d=tue), r, 899)
    assert [d.warn_minutes for d in ds if d.warn_minutes] == [10, 5, 1]


def test_quota_lock_after_midnight_ignored():
    # 5 minutes left at 23:58 -> would run out after midnight; no warning today
    d = Enforcer(set()).step(inp(L(23, 58), rules(weekday=15), used=600))
    assert d.mode == Mode.ALLOWED and d.warn_minutes is None


def test_offline_fail_open_and_fail_closed():
    now = L(10)
    old = now.astimezone(timezone.utc) - timedelta(days=3, seconds=1)
    fresh = now.astimezone(timezone.utc) - timedelta(days=3)
    d = Enforcer(set()).step(inp(now, rules(fallback="fail_open"), last_sync=old))
    assert d.mode == Mode.NOT_ENFORCING
    enf = Enforcer(set())
    d = enf.step(inp(now, rules(fallback="fail_closed"), last_sync=old,
                     override_until=L(0, d=date(2026, 12, 8))))
    assert d.mode == Mode.LOCKED and d.reason == LockReason.OFFLINE and d.newly_locked
    assert d.next_allowed_at is None
    d = Enforcer(set()).step(inp(now, rules(fallback="fail_closed"), last_sync=fresh))
    assert d.mode == Mode.ALLOWED
    d = Enforcer(set()).step(inp(now, rules(fallback="fail_closed"), last_sync=None))
    assert d.mode == Mode.ALLOWED


def test_no_policy_not_enforcing():
    d = Enforcer(set()).step(inp(L(10), None))
    assert d == Decision(Mode.NOT_ENFORCING, None, None, None, None, False)


def test_cannot_enforce_not_enforcing():
    d = Enforcer(set()).step(inp(L(21), rules(schedule=blocked_from(20)), can_enforce=False,
                                 remote=True))
    assert d.mode == Mode.NOT_ENFORCING and not d.newly_locked


def _lock_by_quota(enf, r):
    d = enf.step(inp(L(10), r, used=600, just_started=True))
    assert d.mode == Mode.LOCKED and d.newly_locked
    return d


def test_lock_survives_cannot_enforce_gap():
    enf = Enforcer(set())
    r = rules(weekday=10)
    _lock_by_quota(enf, r)
    d = enf.step(inp(L(10, 0, 1), r, used=600, can_enforce=False))
    assert d.mode == Mode.NOT_ENFORCING
    d = enf.step(inp(L(10, 0, 30), r, used=600, can_enforce=False))
    d = enf.step(inp(L(10, 1), r, used=600))
    assert d.mode == Mode.LOCKED and d.reason == LockReason.QUOTA
    assert d.newly_locked is False


def test_lock_survives_offline_fail_open_gap():
    enf = Enforcer(set())
    r = rules(weekday=10, fallback="fail_open", after_days=1)
    _lock_by_quota(enf, r)
    old = L(10).astimezone(timezone.utc) - timedelta(days=2)
    assert enf.step(inp(L(10, 0, 1), r, used=600, last_sync=old)).mode == Mode.NOT_ENFORCING
    d = enf.step(inp(L(10, 0, 2), r, used=600, last_sync=L(10, 0, 2)))
    assert d.mode == Mode.LOCKED and not d.newly_locked


def test_forced_grace_deadline_survives_gap():
    enf = Enforcer(set())
    r = rules(weekday=10)
    enf.step(inp(L(10), r, used=0))
    assert enf.step(inp(L(10, 0, 1), r, used=700)).mode == Mode.GRACE  # ends 10:01:01
    enf.step(inp(L(10, 0, 30), r, used=700, can_enforce=False))
    d = enf.step(inp(L(10, 0, 40), r, used=700))
    assert d.mode == Mode.GRACE and d.seconds_to_lock == 21
    d = enf.step(inp(L(10, 1, 1), r, used=700))
    assert d.mode == Mode.LOCKED and d.newly_locked


def test_gap_memory_cleared_on_new_day():
    enf = Enforcer(set())
    r = rules(weekday=0)
    _lock_by_quota(enf, r)
    enf.step(inp(L(23, 59), r, used=600, can_enforce=False))
    d = enf.step(inp(L(0, 0, 10, d=date(2026, 12, 8)), r, used=0))
    assert d.mode == Mode.GRACE  # fresh evaluation: forced grace on the new day


def test_lock_continuous_across_midnight_stays_locked():
    enf = Enforcer(set())
    g = blocked_from(23, day=0)
    for s in range(0, 4):
        g[1][s] = False  # Tuesday 00:00-02:00 blocked too
    r = rules(schedule=g)
    assert enf.step(inp(L(23, 30), r, just_started=True)).mode == Mode.LOCKED
    d = enf.step(inp(L(0, 0, 0, d=date(2026, 12, 8)), r))
    assert d.mode == Mode.LOCKED and not d.newly_locked


def test_locked_quota_then_bonus_releases():
    enf = Enforcer(set())
    r = rules(weekday=10)
    _lock_by_quota(enf, r)
    d = enf.step(inp(L(10, 0, 1), r, used=600, bonus=1800))
    assert d.mode == Mode.ALLOWED and d.reason is None
    enf2 = Enforcer(set())
    _lock_by_quota(enf2, r)
    d = enf2.step(inp(L(10, 0, 1), r, used=600, bonus=300))
    assert d.mode == Mode.WARNING and d.reason == LockReason.QUOTA and d.seconds_to_lock == 300


def test_rules_none_then_back_while_violated_is_fresh_evaluation():
    enf = Enforcer(set())
    r = rules(weekday=10)
    _lock_by_quota(enf, r)
    assert enf.step(inp(L(10, 0, 1), None, used=600)).mode == Mode.NOT_ENFORCING
    d = enf.step(inp(L(10, 0, 2), r, used=600))
    assert d.mode == Mode.GRACE and d.seconds_to_lock == 60  # new policy -> forced grace
    d = enf.step(inp(L(10, 1, 2), r, used=600))
    assert d.mode == Mode.LOCKED and d.newly_locked
