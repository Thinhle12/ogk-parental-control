import json

from sqlalchemy import func, select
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


def list_logs(
    db: Session, child_id: int, target_type: str | None = None, limit: int = 50, offset: int = 0
) -> tuple[list[AuditLog], int]:
    """Read-only, newest first, with the total matching count. Audit rows are never updated or deleted."""
    conds = [AuditLog.child_id == child_id]
    if target_type:
        conds.append(AuditLog.target_type == target_type)
    total = db.scalar(select(func.count()).select_from(AuditLog).where(*conds)) or 0
    rows = db.scalars(
        select(AuditLog).where(*conds).order_by(AuditLog.created_at.desc(), AuditLog.id.desc()).limit(limit).offset(offset)
    )
    return list(rows), total
