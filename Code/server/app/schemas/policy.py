
from pydantic import BaseModel, field_validator

from ogk_shared.policy_schema import PolicyRules
from app.schemas.common import UtcDatetime


MAX_APP_RULES = 500
MAX_PROCESS_NAME = 260


class PolicyCreate(BaseModel):
    child_id: int
    rules: PolicyRules

    @field_validator("rules")
    @classmethod
    def _check_app_rules(cls, v: PolicyRules) -> PolicyRules:
        # Limits live here, not in the shared schema, so already-stored policies still load.
        if len(v.app_rules) > MAX_APP_RULES:
            raise ValueError(f"at most {MAX_APP_RULES} app rules")
        for r in v.app_rules:
            if len(r.process_name) > MAX_PROCESS_NAME or "/" in r.process_name or "\\" in r.process_name:
                raise ValueError("process_name must be a bare file name of at most 260 characters")
        return v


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
    rules_json: str  # lets the dashboard editor start from the current rules

    model_config = {"from_attributes": True}
