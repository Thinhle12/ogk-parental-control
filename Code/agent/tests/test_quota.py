from datetime import date

from ogk_agent.core.quota import daily_limit_sec, remaining_sec
from ogk_shared.policy_schema import DailyQuota

Q = DailyQuota(weekday_minutes=60, weekend_minutes=120)


def test_weekend_quota():
    assert daily_limit_sec(Q, date(2026, 12, 12), 0) == 7200  # Saturday
    assert daily_limit_sec(Q, date(2026, 12, 13), 0) == 7200  # Sunday


def test_weekday_quota():
    assert daily_limit_sec(Q, date(2026, 12, 11), 0) == 3600  # Friday


def test_bonus_added():
    assert daily_limit_sec(Q, date(2026, 12, 7), 900) == 3600 + 900


def test_remaining_never_negative():
    assert remaining_sec(60, 100) == 0
    assert remaining_sec(100, 60) == 40
