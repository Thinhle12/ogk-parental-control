import json
import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

Action = Literal["allow", "block"]
CategoryName = Literal["education", "entertainment", "social", "game", "restricted", "uncategorized"]

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


class DailyQuota(BaseModel):
    weekday_minutes: int = Field(ge=0, le=1440)
    weekend_minutes: int = Field(ge=0, le=1440)


class AppRule(BaseModel):
    process_name: str
    sha256: str | None  # None = match by name only (lower confidence)
    action: Action
    category: CategoryName

    @field_validator("sha256")
    @classmethod
    def _check_sha256(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if not _SHA256_RE.match(v):
            raise ValueError("sha256 must be 64 hex characters")
        return v.lower()


class DomainRule(BaseModel):
    domain: str  # also matches subdomains
    action: Action
    category: CategoryName

    @field_validator("domain")
    @classmethod
    def _normalize_domain(cls, v: str) -> str:
        # Accept a pasted URL ("https://www.example.com:443/path") and keep only the host.
        v = v.strip().lower().split("//", 1)[-1]
        v = re.split(r"[/?#]", v, maxsplit=1)[0].rsplit("@", 1)[-1].split(":", 1)[0].rstrip(".")
        if not v:
            raise ValueError("domain must not be empty")
        return v


class PolicyRules(BaseModel):
    """Quy ước weekly_schedule: weekly_schedule[d][slot], d=0 là Thứ Hai (d=6 Chủ Nhật);
    slot = hour*2 + (1 nếu minute >= 30 else 0); True = được dùng;
    giờ theo múi Asia/Ho_Chi_Minh."""

    daily_quota: DailyQuota
    weekly_schedule: list[list[bool]]  # 7 x 48, True = usage allowed
    app_rules: list[AppRule]
    domain_rules: list[DomainRule]
    safe_search_enforced: bool = True
    # Built-in domain groups blocked with no rule; before this field existed: restricted + social.
    blocked_categories: list[CategoryName] = Field(default_factory=lambda: ["restricted", "social"])
    offline_fallback: Literal["fail_open", "fail_closed"]
    offline_fallback_after_days: int = Field(ge=1, le=30)

    @field_validator("weekly_schedule")
    @classmethod
    def _check_schedule(cls, v: list[list[bool]]) -> list[list[bool]]:
        if len(v) != 7 or any(len(row) != 48 for row in v):
            raise ValueError("weekly_schedule must be 7 rows of 48 slots")
        return v


def canonical_json(rules: PolicyRules) -> str:
    return json.dumps(rules.model_dump(mode="json"), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
