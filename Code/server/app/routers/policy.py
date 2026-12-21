from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.errors import DomainError
from app.models import Device, Parent
from app.schemas.policy import PolicyCreate, PolicyCreated, PolicyCurrent, PolicyHistoryItem
from app.security.rbac import client_ip, require_device, require_parent, require_reader
from app.security.signing import public_key_b64
from app.services import policy_service
from app.services.enrollment_service import list_devices
from ogk_shared.dnscategories import CATEGORY_DOMAINS

router = APIRouter(prefix="/policy", tags=["policy"])


@router.post("", status_code=201, response_model=PolicyCreated)
def create_policy(
    body: PolicyCreate, request: Request, parent: Parent = Depends(require_parent), db: Session = Depends(get_db)
):
    p = policy_service.create_policy(
        db, request.app.state.private_key, parent.id, body.child_id, body.rules, client_ip(request)
    )
    hub = request.app.state.hub
    for device in list_devices(db, body.child_id):
        if device.revoked_at is None:
            hub.notify_policy_changed(device.id, p.version)  # non-blocking; the heartbeat reports it anyway
    return {"policy_id": p.id, "version": p.version}


# Groups a parent can switch on in the policy; "education" and "uncategorized" are never blocked by group.
BLOCKABLE_GROUPS = ("social", "game", "entertainment", "restricted")


@router.get("/categories", response_model=dict[str, list[str]])
def policy_categories(_: Parent = Depends(require_parent)):
    """The built-in domains of each blockable group, so the parent can see what a checkbox blocks."""
    return {g: sorted(CATEGORY_DOMAINS[g]) for g in BLOCKABLE_GROUPS}


@router.get("/current", response_model=PolicyCurrent)
def current_policy(request: Request, device: Device = Depends(require_device), db: Session = Depends(get_db)):
    p = policy_service.get_current_policy(db, device.child_id)
    if p is None:
        raise DomainError(404, "POLICY_NOT_FOUND", "No policy set for this child")
    return {
        "policy_id": p.id,
        "version": p.version,
        "rules_json": p.rules_json,
        "signature": p.signature,
        "server_public_key": public_key_b64(request.app.state.private_key),
    }


@router.get("/history", response_model=list[PolicyHistoryItem])
def policy_history(child_id: int = Depends(require_reader), db: Session = Depends(get_db)):
    return policy_service.list_history(db, child_id)
