from typing import Literal

from pydantic import BaseModel


class CommandCreate(BaseModel):
    device_id: int
    type: Literal["lock_now", "unlock", "cancel_unlock", "extend_minutes"]
    payload: dict | None = None


class CommandCreated(BaseModel):
    id: int
