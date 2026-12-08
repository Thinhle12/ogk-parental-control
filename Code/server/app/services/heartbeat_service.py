import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import clock
from app.models import Command, Device
from app.services.policy_service import get_current_policy


def pending_commands(db: Session, device_id: int) -> list[Command]:
    return list(
        db.scalars(
            select(Command)
            .where(Command.device_id == device_id, Command.acked_at.is_(None))
            .order_by(Command.created_at, Command.id)
        )
    )


def command_payload(c: Command) -> dict:
    return {"id": c.id, "type": c.type, "payload": json.loads(c.payload_json), "created_at": c.created_at}


def heartbeat(db: Session, device: Device, policy_version: int | None, quota_used_today_sec: int, status: str) -> dict:
    now = clock.utcnow()
    device.last_seen_at = now
    current = get_current_policy(db, device.child_id)
    current_version = current.version if current else None
    pending = pending_commands(db, device.id)
    for c in pending:
        if c.delivered_at is None:
            c.delivered_at = now
    db.commit()
    return {
        "policy_version_current": current_version,
        "policy_changed": current_version is not None and policy_version != current_version,
        "pending_commands": [command_payload(c) for c in pending],
    }
