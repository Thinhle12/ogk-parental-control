import json

from sqlalchemy.orm import Session

from app import clock
from app.errors import DomainError, not_found
from app.models import Command, Device
from app.services import audit_service
from ogk_shared.enums import CommandType

MAX_EXTEND_MINUTES = 240


def _invalid(message: str) -> DomainError:
    return DomainError(422, "INVALID_PAYLOAD", message)


def create_command(
    db: Session,
    *,
    device_id: int,
    type: CommandType,
    payload: dict | None,
    parent_id: int | None,
    ip: str | None,
) -> Command:
    if type == CommandType.extend_minutes:
        minutes = (payload or {}).get("minutes")
        if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= MAX_EXTEND_MINUTES:
            raise _invalid(f"extend_minutes requires payload.minutes between 1 and {MAX_EXTEND_MINUTES}")
        clean = {"minutes": minutes}
    elif payload:
        raise _invalid(f"{type.value} takes no payload")
    else:
        clean = {}
    device = db.get(Device, device_id)
    if device is None:
        raise not_found("Device")
    if device.revoked_at is not None:
        raise DomainError(409, "DEVICE_REVOKED", "Device has been revoked")
    command = Command(
        device_id=device_id, type=type.value, payload_json=json.dumps(clean), created_by_parent_id=parent_id
    )
    db.add(command)
    db.flush()
    audit_service.record(
        db,
        actor_type="parent" if parent_id is not None else "system",
        actor_id=parent_id,
        action="command.create",
        target_type="command",
        target_id=command.id,
        child_id=device.child_id,
        old=None,
        new={"device_id": device_id, "type": type.value, "payload": clean},
        ip=ip,
    )
    return command  # flush only: the caller commits, so callers can compose it in one transaction


def ack_command(db: Session, device_id: int, command_id: int) -> None:
    command = db.get(Command, command_id)
    if command is None or command.device_id != device_id:
        raise not_found("Command")
    if command.acked_at is None:
        command.acked_at = clock.utcnow()
        if command.delivered_at is None:  # pushed live over the WebSocket: delivered by now
            command.delivered_at = command.acked_at
        db.commit()
