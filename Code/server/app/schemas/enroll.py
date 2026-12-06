from datetime import datetime

from pydantic import BaseModel, Field


class PairingCodeCreate(BaseModel):
    child_id: int | None = None


class PairingCodeOut(BaseModel):
    code: str
    expires_at: datetime


class ClaimRequest(BaseModel):
    code: str = Field(min_length=1, max_length=32)
    fingerprint: str = Field(min_length=1, max_length=512)
    device_name: str = Field(min_length=1, max_length=100)
    child_name: str | None = Field(default=None, min_length=1, max_length=100)
    birth_year: int | None = Field(default=None, ge=2000)


class ClaimOut(BaseModel):
    device_id: int
    child_id: int
    access_token: str
    refresh_token: str
    access_expires_at: datetime


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=256)


class RefreshOut(BaseModel):
    access_token: str
    refresh_token: str
    access_expires_at: datetime
