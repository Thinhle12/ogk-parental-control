from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ogk_shared.enums import RequestType
from app.schemas.common import UtcDatetime


class RequestCreate(BaseModel):
    type: RequestType
    message: str = Field(default="", max_length=500)


class RequestCreated(BaseModel):
    id: int
    status: str


class RequestResolve(BaseModel):
    decision: Literal["approved", "denied"]
    response_message: str = Field(min_length=1, max_length=500)
    minutes: int = Field(default=15, ge=1, le=240)


class RequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    child_id: int
    device_id: int
    type: str
    message: str | None
    status: str
    created_at: UtcDatetime
    resolved_at: UtcDatetime | None
    response_message: str | None
