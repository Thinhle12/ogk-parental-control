import json

from sqlalchemy.orm import Session

from app.models import AuditLog


def record(
    db: Session,
    *,
    actor_type: str,
    actor_id: int | None,
    action: str,
    target_type: str,
    target_id: int | None,
    child_id: int | None,
    old: dict | None,
    new: dict | None,
    ip: str | None,
) -> AuditLog:
    """Adds the audit row to the session (flushed, not committed): the caller commits atomically with the change."""
    row = AuditLog(
        actor_type=actor_type,
        actor_id=actor_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        child_id=child_id,
        old_value_json=json.dumps(old) if old is not None else None,
        new_value_json=json.dumps(new) if new is not None else None,
        ip_address=ip,
    )
    db.add(row)
    db.flush()
    return row
