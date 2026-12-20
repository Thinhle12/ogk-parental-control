"""Pure DNS filtering decision (spec 4.1). No sockets, no Windows."""
from __future__ import annotations

from enum import StrEnum

from ogk_shared.policy_schema import DomainRule

from ogk_agent.core.dnscategories import (
    ALWAYS_ALLOWED_DOMAINS,
    CATEGORY_DOMAINS,
    DEFAULT_BLOCKED_CATEGORIES,
    DOH_DOMAINS,
    SAFESEARCH_CNAME,
)


class Decision(StrEnum):
    allow = "allow"
    block = "block"


def normalize(name: str) -> str:
    return name.strip().lower().rstrip(".")


def _candidates(name: str) -> list[str]:
    """Most specific first: a.b.example.com, b.example.com, example.com (never the bare TLD)."""
    labels = name.split(".")
    return [".".join(labels[i:]) for i in range(len(labels) - 1)] or [name]


_CATEGORY_OF = {d: c for c, ds in CATEGORY_DOMAINS.items() for d in ds}


def decide_domain(name: str, rules: list[DomainRule],
                  blocked_categories: frozenset[str] = DEFAULT_BLOCKED_CATEGORIES) -> Decision:
    name = normalize(name)
    cands = _candidates(name)
    if any(c in ALWAYS_ALLOWED_DOMAINS for c in cands):
        return Decision.allow  # permanent exemption: no rule, group or DoH list can override it
    by_domain: dict[str, set[str]] = {}
    for r in rules:
        by_domain.setdefault(r.domain, set()).add(r.action)
    rule_action = None
    for c in cands:
        if c in by_domain:
            rule_action = "block" if "block" in by_domain[c] else "allow"
            break
    if rule_action == "allow":
        return Decision.allow
    if rule_action == "block":
        return Decision.block
    if any(c in DOH_DOMAINS for c in cands):
        return Decision.block
    for c in cands:
        cat = _CATEGORY_OF.get(c)
        if cat is not None:
            return Decision.block if cat in blocked_categories else Decision.allow
    return Decision.allow


def category_of(name: str, rules: list[DomainRule]) -> str | None:
    """Why ``name`` is blocked, for the child's notice: the parent's rule group, else the built-in
    group; ``None`` for the DoH list (which has no child-friendly group)."""
    cands = _candidates(normalize(name))
    for c in cands:
        for r in rules:
            if r.domain == c and r.action == "block":
                return r.category
    if any(c in DOH_DOMAINS for c in cands):
        return None
    for c in cands:
        if c in _CATEGORY_OF:
            return _CATEGORY_OF[c]
    return None


def safesearch_target(name: str) -> str | None:
    return SAFESEARCH_CNAME.get(normalize(name))
