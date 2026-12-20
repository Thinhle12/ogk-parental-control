from pathlib import Path

import pytest
from ogk_shared.policy_schema import DomainRule

from ogk_agent.core import dnscategories as cats
from ogk_agent.core.dnsfilter import Decision, decide_domain, normalize, safesearch_target

DATA = Path(__file__).parent / "data"


def r(domain, action="block"):
    return DomainRule(domain=domain, action=action, category="uncategorized")


def names(file):
    return [x.strip() for x in (DATA / file).read_text().splitlines() if x.strip()]


def test_table_has_at_least_200_entries_in_all_groups():
    all_names = [d for ds in cats.CATEGORY_DOMAINS.values() for d in ds]
    assert len(all_names) >= 200 and len(all_names) == len(set(all_names))
    assert all(d == normalize(d) for d in all_names)
    for c in ("education", "entertainment", "social", "game", "restricted"):
        assert len(cats.CATEGORY_DOMAINS[c]) >= 20, c
    assert set(cats.CATEGORY_DOMAINS) == {"education", "entertainment", "social", "game", "restricted", "uncategorized"}


def test_normalize():
    assert normalize(" WWW.Example.COM. ") == "www.example.com"


def test_unknown_domain_allowed():
    assert decide_domain("some-unknown-site.example", []) == Decision.allow


def test_default_blocks_social_and_restricted_subdomains():
    assert decide_domain("m.facebook.com", []) == Decision.block
    assert decide_domain("bet365.com", []) == Decision.block
    assert decide_domain("wikipedia.org", []) == Decision.allow
    assert decide_domain("vi.wikipedia.org", []) == Decision.allow
    assert decide_domain("roblox.com", []) == Decision.allow  # game: not blocked by default


def test_notfacebook_suffix_trap():
    assert decide_domain("notfacebook.com", []) == Decision.allow
    assert decide_domain("facebook.com.evil.example", []) == Decision.allow


def test_policy_block_matches_subdomains():
    assert decide_domain("a.b.example.com", [r("example.com")]) == Decision.block


def test_policy_allow_overrides_category():
    assert decide_domain("www.facebook.com", [r("facebook.com", "allow")]) == Decision.allow


def test_more_specific_rule_wins():
    rules = [r("example.com", "block"), r("kids.example.com", "allow")]
    assert decide_domain("x.kids.example.com", rules) == Decision.allow
    assert decide_domain("www.example.com", rules) == Decision.block


def test_block_wins_same_specificity():
    assert decide_domain("example.com", [r("example.com", "allow"), r("example.com", "block")]) == Decision.block


def test_doh_blocked_unless_explicitly_allowed():
    assert decide_domain("dns.google", []) == Decision.block
    assert decide_domain("x.cloudflare-dns.com", []) == Decision.block
    assert decide_domain("dns.google", [r("dns.google", "allow")]) == Decision.allow


def test_safesearch_targets():
    assert safesearch_target("www.google.com") == "forcesafesearch.google.com"
    assert safesearch_target("google.com.vn") == "forcesafesearch.google.com"
    assert safesearch_target("www.bing.com") == "strict.bing.com"
    assert safesearch_target("www.youtube.com") == "restrict.youtube.com"
    assert safesearch_target("duckduckgo.com") == "safe.duckduckgo.com"
    assert safesearch_target("www.wikipedia.org") is None
    assert safesearch_target("mail.google.com") is None


def test_blocks_at_least_95_percent_of_50_test_domains():
    blocked = names("dns_blocked_50.txt")
    assert len(blocked) == 50
    hit = sum(decide_domain(d, []) == Decision.block for d in blocked)
    assert hit / 50 >= 0.95


def test_zero_false_positives_on_20_education_domains():
    edu = names("dns_education_20.txt")
    assert len(edu) == 20
    assert [d for d in edu if decide_domain(d, []) == Decision.block] == []


def test_simulated_neutral_domains_blocked_by_rule_and_not_without_one():
    sim = names("dns_simulated_10.txt")
    assert len(sim) == 10 and all(d.endswith(".ogk.invalid") for d in sim)  # neutral, never real content
    assert all(decide_domain(d, []) == Decision.allow for d in sim)
    assert all(decide_domain(d, [r(d)]) == Decision.block for d in sim)


def test_appendix_group_sizes_behave_by_default():
    ent, game = cats.CATEGORY_DOMAINS["entertainment"][:10], cats.CATEGORY_DOMAINS["game"][:7]
    social, doh = cats.CATEGORY_DOMAINS["social"][:8], list(cats.DOH_DOMAINS[:5])
    assert [d for d in ent + game if decide_domain(d, []) == Decision.block] == []
    assert all(decide_domain(d, []) == Decision.block for d in [*social, *doh])
    assert len(ent) == 10 and len(game) == 7 and len(social) == 8 and len(doh) == 5


def test_blocked_categories_come_from_the_policy():
    from ogk_agent.core.dnsfilter import Decision, decide_domain

    assert decide_domain("roblox.com", []) == Decision.allow  # games are not blocked by default
    assert decide_domain("roblox.com", [], frozenset({"game"})) == Decision.block
    assert decide_domain("facebook.com", [], frozenset({"game"})) == Decision.allow  # social not selected
    allow = [DomainRule(domain="roblox.com", action="allow", category="game")]
    assert decide_domain("www.roblox.com", allow, frozenset({"game"})) == Decision.allow
