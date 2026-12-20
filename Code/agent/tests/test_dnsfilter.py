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


def appendix(group):
    rows = [x for x in (DATA / "appendix_60.csv").read_text(encoding="utf-8").splitlines()
            if x.strip() and not x.startswith("#")][1:]
    return [dom for g, dom in (x.split(",") for x in rows) if g == group]


def test_appendix_dataset_has_the_60_domains_of_the_assignment():
    sizes = {g: len(appendix(g)) for g in
             ("education", "kids_entertainment", "social", "game", "doh", "simulated")}
    assert sizes == {"education": 20, "kids_entertainment": 10, "social": 8, "game": 7, "doh": 5,
                     "simulated": 10}
    every = [d for g in sizes for d in appendix(g)]
    assert len(set(every)) == 60


def test_zero_false_positives_on_20_education_domains():
    assert [d for d in appendix("education") if decide_domain(d, []) == Decision.block] == []


def test_kids_entertainment_is_allowed_by_default_and_belongs_to_the_entertainment_group():
    kids = appendix("kids_entertainment")
    assert all(decide_domain(d, []) == Decision.allow for d in kids)
    assert all(d in cats.CATEGORY_DOMAINS["entertainment"] for d in kids)
    assert all(decide_domain(d, [], frozenset({"entertainment"})) == Decision.block for d in kids)


def test_simulated_neutral_domains_blocked_by_rule_and_not_without_one():
    sim = appendix("simulated")
    assert all(d.endswith(".ogk.invalid") for d in sim)  # neutral, never real content
    assert all(decide_domain(d, []) == Decision.allow for d in sim)
    assert all(decide_domain(d, [r(d)]) == Decision.block for d in sim)


def test_appendix_social_game_and_doh_groups_behave_by_default():
    assert all(decide_domain(d, []) == Decision.block for d in appendix("social") + appendix("doh"))
    assert all(decide_domain(d, []) == Decision.allow for d in appendix("game"))  # a parent's choice
    assert all(decide_domain(d, [], frozenset({"game"})) == Decision.block for d in appendix("game"))
    allow = [DomainRule(domain=d, action="allow", category="uncategorized") for d in appendix("doh")]
    assert all(decide_domain(d, allow) == Decision.allow for d in appendix("doh"))  # unless allowed


def test_blocked_categories_come_from_the_policy():
    from ogk_agent.core.dnsfilter import Decision, decide_domain

    assert decide_domain("roblox.com", []) == Decision.allow  # games are not blocked by default
    assert decide_domain("roblox.com", [], frozenset({"game"})) == Decision.block
    assert decide_domain("facebook.com", [], frozenset({"game"})) == Decision.allow  # social not selected
    allow = [DomainRule(domain="roblox.com", action="allow", category="game")]
    assert decide_domain("www.roblox.com", allow, frozenset({"game"})) == Decision.allow


def test_permanent_exemptions_beat_every_rule_group_and_the_doh_list():
    exempt = ["hcmus.edu.vn", "www.truonghoc.edu.vn", "moet.gov.vn", "tongdai111.vn", "114.vn", "vnedu.vn"]
    block_all = frozenset(cats.CATEGORY_DOMAINS)
    rules = [DomainRule(domain=d, action="block", category="social") for d in exempt]
    for d in exempt:
        assert decide_domain(d, rules, block_all) == Decision.allow
    assert decide_domain("evil-edu.vn", [DomainRule(domain="evil-edu.vn", action="block",
                                                    category="social")]) == Decision.block  # look-alike


def test_category_of_explains_the_block():
    from ogk_agent.core.dnsfilter import category_of

    assert category_of("m.facebook.com", []) == "social"
    assert category_of("example.org", [DomainRule(domain="example.org", action="block", category="game")]) == "game"
    assert category_of("dns.google", []) is None  # DoH list: no child-friendly group
    assert category_of("unknown.example", []) is None
