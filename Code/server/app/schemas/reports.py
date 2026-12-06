from typing import Literal

from pydantic import BaseModel
from app.schemas.common import UtcDatetime


class Bucket(BaseModel):
    date: str
    total_sec: int


class TopApp(BaseModel):
    subject: str
    total_sec: int


class TopDomain(BaseModel):
    subject: str
    count: int


class RecentRequest(BaseModel):
    id: int
    type: str
    status: str
    message: str | None
    response_message: str | None
    created_at: UtcDatetime


class SummaryOut(BaseModel):
    range: Literal["day", "week"]
    buckets: list[Bucket]
    top_apps: list[TopApp]
    top_domains: list[TopDomain]
    blocked_count: int
    recent_requests: list[RecentRequest]
