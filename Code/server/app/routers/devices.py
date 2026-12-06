from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Parent
from app.security.rbac import client_ip, require_parent
from app.services import enrollment_service

router = APIRouter(prefix="/devices", tags=["devices"])


@router.post("/{device_id}/revoke", status_code=204)
def revoke(device_id: int, request: Request, parent: Parent = Depends(require_parent), db: Session = Depends(get_db)):
    enrollment_service.revoke_device(db, parent.id, device_id, client_ip(request))
    return Response(status_code=204)
