"""Admin role: account housekeeping only. Admins never see children's activity data."""
from datetime import datetime

from fastapi import APIRouter, Depends, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import clock
from app.database import get_db
from app.errors import not_found
from app.models import Child, Parent
from app.security.rbac import require_admin

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/accounts")
def accounts(_: Parent = Depends(require_admin), db: Session = Depends(get_db)):
    now = clock.utcnow()
    counts = dict(db.execute(select(Child.parent_id, func.count()).group_by(Child.parent_id)).all())
    return [
        {
            "id": p.id,
            "email": p.email,
            "role": p.role,
            "locked": p.locked_until is not None and p.locked_until > now,
            "children": counts.get(p.id, 0),
            "created_at": p.created_at,
        }
        for p in db.scalars(select(Parent).order_by(Parent.id))
    ]


@router.post("/accounts/{parent_id}/unlock", status_code=204)
def unlock(parent_id: int, _: Parent = Depends(require_admin), db: Session = Depends(get_db)):
    target = db.get(Parent, parent_id)
    if target is None:
        raise not_found("Account")
    target.failed_login_count = 0
    target.locked_until = None
    db.commit()
    return Response(status_code=204)
