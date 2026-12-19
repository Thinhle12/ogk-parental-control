import pytest
from pydantic import ValidationError

from ogk_shared.policy_schema import AppRule, DomainRule, PolicyRules, canonical_json


def valid_rules(**over):
    base = dict(
        daily_quota={"weekday_minutes": 90, "weekend_minutes": 120},
        weekly_schedule=[[True] * 48 for _ in range(7)],
        app_rules=[],
        domain_rules=[],
        offline_fallback="fail_closed",
        offline_fallback_after_days=3,
    )
    base.update(over)
    return base


def test_valid_rules_roundtrip():
    r = PolicyRules(**valid_rules())
    assert PolicyRules.model_validate_json(canonical_json(r)) == r


def test_schedule_must_be_7x48():
    with pytest.raises(ValidationError):
        PolicyRules(**valid_rules(weekly_schedule=[[True] * 48] * 6))
    with pytest.raises(ValidationError):
        PolicyRules(**valid_rules(weekly_schedule=[[True] * 47] * 7))


def test_quota_bounds():
    with pytest.raises(ValidationError):
        PolicyRules(**valid_rules(daily_quota={"weekday_minutes": -1, "weekend_minutes": 10}))
    with pytest.raises(ValidationError):
        PolicyRules(**valid_rules(daily_quota={"weekday_minutes": 1441, "weekend_minutes": 10}))


def test_sha256_must_be_64_hex_or_none():
    with pytest.raises(ValidationError):
        AppRule(process_name="a.exe", sha256="xyz", action="block", category="game")
    assert AppRule(process_name="a.exe", sha256=None, action="block", category="game")
    assert AppRule(process_name="a.exe", sha256="A" * 64, action="block", category="game").sha256 == "a" * 64


def test_domain_normalized_lowercase_no_trailing_dot():
    assert DomainRule(domain="Example.COM.", action="block", category="game").domain == "example.com"


def test_offline_fallback_after_days_positive():
    with pytest.raises(ValidationError):
        PolicyRules(**valid_rules(offline_fallback_after_days=0))


def test_canonical_json_is_stable_and_compact():
    s = canonical_json(PolicyRules(**valid_rules()))
    assert " " not in s and s == canonical_json(PolicyRules.model_validate_json(s))
    assert s.index('"app_rules"') < s.index('"daily_quota"')


@pytest.mark.parametrize("bad", ["", "   ", ".", " . "])
def test_empty_domain_rejected(bad):
    with pytest.raises(ValidationError):
        DomainRule(domain=bad, action="block", category="game")


@pytest.mark.parametrize("pasted", [
    "https://www.youtube.com/", "HTTP://www.YouTube.com:443/watch?v=1#t", "user@www.youtube.com/x", "www.youtube.com.",
])
def test_domain_rule_keeps_only_the_host_of_a_pasted_url(pasted):
    assert DomainRule(domain=pasted, action="block", category="game").domain == "www.youtube.com"


@pytest.mark.parametrize("bad", ["https://", "https:///path", "//"])
def test_url_without_host_rejected(bad):
    with pytest.raises(ValidationError):
        DomainRule(domain=bad, action="block", category="game")
