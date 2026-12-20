from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app import clock
from app.database import get_db
from app.models import Child, Parent
from app.schemas.enroll import (
    ClaimOut,
    ClaimRequest,
    PairingCodeCreate,
    PairingCodeOut,
    RefreshOut,
    RefreshRequest,
)
from app.security.rbac import client_ip, require_parent
from app.security.signing import public_key_b64
from app.security.tokens import ACCESS_TTL, rotate_refresh_token
from app.services import enrollment_service, policy_service

router = APIRouter(prefix="/enroll", tags=["enroll"])


@router.post("/pairing-codes", status_code=201, response_model=PairingCodeOut)
def create_pairing_code(
    body: PairingCodeCreate, request: Request, parent: Parent = Depends(require_parent), db: Session = Depends(get_db)
):
    return enrollment_service.create_pairing_code(db, parent.id, body.child_id, client_ip(request))


@router.post("/claim", status_code=201, response_model=ClaimOut)
def claim(body: ClaimRequest, request: Request, db: Session = Depends(get_db)):
    device, access, refresh = enrollment_service.claim(
        db, body.code, body.fingerprint, body.device_name, body.child_name, body.birth_year
    )
    if body.birth_year is not None:  # this pairing created the child: it starts with the age defaults
        child = db.get(Child, device.child_id)
        policy_service.ensure_default_policy(
            db, request.app.state.private_key, child.parent_id, child.id, client_ip(request))
    return ClaimOut(
        device_id=device.id,
        child_id=device.child_id,
        access_token=access,
        refresh_token=refresh,
        access_expires_at=clock.utcnow() + ACCESS_TTL,
        server_public_key=public_key_b64(request.app.state.private_key),
    )


@router.post("/refresh", response_model=RefreshOut)
def refresh(body: RefreshRequest, db: Session = Depends(get_db)):
    access, new_refresh = rotate_refresh_token(db, body.refresh_token)
    return RefreshOut(
        access_token=access, refresh_token=new_refresh, access_expires_at=clock.utcnow() + ACCESS_TTL
    )
