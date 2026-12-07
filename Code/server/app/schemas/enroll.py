
from pydantic import BaseModel, Field, field_validator

from app.schemas.children import check_birth_year_not_future
from app.schemas.common import UtcDatetime


class PairingCodeCreate(BaseModel):
    child_id: int | None = None


class PairingCodeOut(BaseModel):
    code: str
    expires_at: UtcDatetime


class ClaimRequest(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    fingerprint: str = Field(min_length=1, max_length=512)
    device_name: str = Field(min_length=1, max_length=100)
    child_name: str | None = Field(default=None, min_length=1, max_length=100)
    birth_year: int | None = Field(default=None, ge=2000)

    _not_future = field_validator("birth_year")(check_birth_year_not_future)


class ClaimOut(BaseModel):
    device_id: int
    child_id: int
    access_token: str
    refresh_token: str
    access_expires_at: UtcDatetime
    server_public_key: str


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=256)


class RefreshOut(BaseModel):
    access_token: str
    refresh_token: str
    access_expires_at: UtcDatetime
