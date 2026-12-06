import json

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database import get_db
from app.schemas.audit import AuditItemOut, AuditListOut
from app.security.rbac import require_reader
from app.services import audit_service

router = APIRouter(tags=["audit"])


def _load(text: str | None) -> dict | None:
    return json.loads(text) if text else None


@router.get("/audit", response_model=AuditListOut)
def list_audit(
    child_id: int = Depends(require_reader),
    target_type: str | None = None,
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    rows, total = audit_service.list_logs(db, child_id, target_type, limit, offset)
    items = [
        AuditItemOut(
            actor_type=r.actor_type, actor_id=r.actor_id, action=r.action, target_type=r.target_type,
            target_id=r.target_id, old_value=_load(r.old_value_json), new_value=_load(r.new_value_json),
            ip_address=r.ip_address, created_at=r.created_at,
        )
        for r in rows
    ]
    return AuditListOut(items=items, total=total)
