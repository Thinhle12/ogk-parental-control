from typing import Any

from pydantic import BaseModel, Field
from app.schemas.common import UtcDatetime


class HeartbeatIn(BaseModel):
    policy_version: int | None = None
    quota_used_today_sec: int = Field(ge=0)
    status: str = Field(max_length=32)


class PendingCommand(BaseModel):
    id: int
    type: str
    payload: dict[str, Any]
    created_at: UtcDatetime


class HeartbeatOut(BaseModel):
    policy_version_current: int | None
    policy_changed: bool
    pending_commands: list[PendingCommand]
