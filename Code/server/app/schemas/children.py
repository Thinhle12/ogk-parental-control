from pydantic import BaseModel, Field, field_validator

from app import clock
from app.schemas.common import UtcDatetime


def check_birth_year_not_future(v: int | None) -> int | None:
    if v is not None and v > clock.utcnow().year:
        raise ValueError("birth_year cannot be in the future")
    return v


class ChildCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    birth_year: int = Field(ge=2000)

    _not_future = field_validator("birth_year")(check_birth_year_not_future)


class ChildOut(BaseModel):
    id: int
    name: str
    birth_year: int

    model_config = {"from_attributes": True}


class DeviceOut(BaseModel):
    id: int
    name: str
    enrolled_at: UtcDatetime
    last_seen_at: UtcDatetime | None
    revoked_at: UtcDatetime | None

    model_config = {"from_attributes": True}
