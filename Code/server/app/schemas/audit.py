
from pydantic import BaseModel
from app.schemas.common import UtcDatetime


class AuditItemOut(BaseModel):
    actor_type: str
    actor_id: int | None
    action: str
    target_type: str
    target_id: int | None
    old_value: dict | None
    new_value: dict | None
    ip_address: str | None
    created_at: UtcDatetime


class AuditListOut(BaseModel):
    items: list[AuditItemOut]
    total: int
