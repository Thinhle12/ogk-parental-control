from datetime import datetime, timezone

from pydantic import BaseModel, ConfigDict, Field, field_validator

from ogk_shared.enums import EventType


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
        return v.astimezone(timezone.utc).replace(tzinfo=None)


class EventBatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: list[EventIn] = Field(min_length=1, max_length=500)


class EventBatchOut(BaseModel):
    accepted: int
    duplicates: int
