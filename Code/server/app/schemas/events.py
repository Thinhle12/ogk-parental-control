import re
from datetime import datetime, timedelta, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app import clock
from ogk_shared.enums import EventType


MAX_FUTURE_SKEW = timedelta(days=1)
_FORBIDDEN_SUBJECT = re.compile(r"://|[/?#\x00-\x1f\x7f]")


class EventIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=8, max_length=128)
    ts: datetime
    type: EventType
    subject: str = Field(min_length=1, max_length=253)
    duration_sec: int | None = Field(default=None, ge=0, le=86400)
    policy_id: int | None = None

    @field_validator("ts")
    @classmethod
    def _aware_to_naive_utc(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.utcoffset() is None:
            raise ValueError("ts must be timezone-aware")
        v = v.astimezone(timezone.utc).replace(tzinfo=None)
        if v > clock.utcnow() + MAX_FUTURE_SKEW:
            raise ValueError("ts is too far in the future")
        return v

    @field_validator("subject")
    @classmethod
    def _no_urls_in_subject(cls, v: str) -> str:
        if _FORBIDDEN_SUBJECT.search(v):
            raise ValueError("subject must not contain URLs, paths or control characters")
        return v


class EventBatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[EventIn] = Field(min_length=1, max_length=500)


class EventBatchOut(BaseModel):
    accepted: int
    duplicates: int
