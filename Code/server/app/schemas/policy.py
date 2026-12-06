
from pydantic import BaseModel

from ogk_shared.policy_schema import PolicyRules
from app.schemas.common import UtcDatetime


class PolicyCreate(BaseModel):
    child_id: int
    rules: PolicyRules


class PolicyCreated(BaseModel):
    policy_id: int
    version: int


class PolicyCurrent(BaseModel):
    policy_id: int
    version: int
    rules_json: str
    signature: str
    server_public_key: str


class PolicyHistoryItem(BaseModel):
    version: int
    created_by_parent_id: int | None
    created_at: UtcDatetime
    is_active: bool

    model_config = {"from_attributes": True}
