import json

import pytest

from ogk_shared.policy_defaults import default_rules_for_age
from ogk_shared.policy_schema import PolicyRules, canonical_json


@pytest.mark.parametrize("age", [6, 9, 11])
def test_young_children_get_the_strict_defaults(age):
    r = default_rules_for_age(age)
    assert (r.daily_quota.weekday_minutes, r.daily_quota.weekend_minutes) == (60, 90)
    assert set(r.blocked_categories) == {"restricted", "social", "game"}
    assert r.safe_search_enforced
    assert r.weekly_schedule[0][13] is False and r.weekly_schedule[0][14] is True and r.weekly_schedule[0][39] is True
    assert r.weekly_schedule[6][40] is False  # nothing after 20:00


@pytest.mark.parametrize("age", [12, 15, 17])
def test_older_children_get_the_milder_defaults(age):
    r = default_rules_for_age(age)
    assert (r.daily_quota.weekday_minutes, r.daily_quota.weekend_minutes) == (120, 180)
    assert set(r.blocked_categories) == {"restricted", "social"}


def test_defaults_roundtrip_through_canonical_json():
    r = default_rules_for_age(8)
    assert PolicyRules.model_validate(json.loads(canonical_json(r))) == r


def test_policy_without_blocked_categories_keeps_the_old_behaviour():
    data = json.loads(canonical_json(default_rules_for_age(14)))
    del data["blocked_categories"]
    assert PolicyRules.model_validate(data).blocked_categories == ["restricted", "social"]
