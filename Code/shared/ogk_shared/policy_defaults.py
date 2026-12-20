"""Default policy a new child starts with, by age (the parent can change everything afterwards)."""
from __future__ import annotations

from ogk_shared.policy_schema import DailyQuota, PolicyRules

CHILD_MAX_AGE = 11  # 6-11: the strict band; 12 and over get the milder one


def _schedule(first_slot: int, last_slot: int) -> list[list[bool]]:
    """Every day usable from slot ``first_slot`` up to (not including) ``last_slot`` (30-minute slots)."""
    return [[first_slot <= s < last_slot for s in range(48)] for _ in range(7)]


def default_rules_for_age(age: int) -> PolicyRules:
    if age <= CHILD_MAX_AGE:
        return PolicyRules(
            daily_quota=DailyQuota(weekday_minutes=60, weekend_minutes=90),
            weekly_schedule=_schedule(14, 40),  # 07:00 - 20:00
            app_rules=[], domain_rules=[], safe_search_enforced=True,
            blocked_categories=["restricted", "social", "game"],
            offline_fallback="fail_open", offline_fallback_after_days=3,
        )
    return PolicyRules(
        daily_quota=DailyQuota(weekday_minutes=120, weekend_minutes=180),
        weekly_schedule=_schedule(14, 42),  # 07:00 - 21:00
        app_rules=[], domain_rules=[], safe_search_enforced=True,
        blocked_categories=["restricted", "social"],
        offline_fallback="fail_open", offline_fallback_after_days=3,
    )
