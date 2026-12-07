"""Daily quota math."""
from __future__ import annotations

from datetime import date

from ogk_shared.policy_schema import DailyQuota


def daily_limit_sec(quota: DailyQuota, local_date: date, bonus_sec: int) -> int:
    minutes = quota.weekend_minutes if local_date.weekday() >= 5 else quota.weekday_minutes
    return minutes * 60 + bonus_sec


def remaining_sec(limit_sec: int, used_sec: int) -> int:
    return max(0, limit_sec - used_sec)
