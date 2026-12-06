from typing import Literal

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import clock
from app.errors import DomainError, not_found
from app.models import ChildRequest, Device
from app.services import audit_service, child_service, command_service
from ogk_shared.enums import CommandType, RequestStatus, RequestType


def create_request(db: Session, device: Device, type: RequestType, message: str) -> ChildRequest:
    req = ChildRequest(
        child_id=device.child_id,
        device_id=device.id,
        type=type.value,
        message=message,
        status=RequestStatus.pending.value,
    )
    db.add(req)
    db.flush()
    return req


def list_requests(
    db: Session, parent_id: int | None, child_id: int, status: RequestStatus | None
) -> list[ChildRequest]:
    """Newest first. Access to child_id is checked by the caller (require_reader)."""
    stmt = select(ChildRequest).where(ChildRequest.child_id == child_id)
    if status is not None:
        stmt = stmt.where(ChildRequest.status == status.value)
    return list(db.scalars(stmt.order_by(ChildRequest.created_at.desc(), ChildRequest.id.desc())))


def resolve_request(
    db: Session,
    parent_id: int,
    request_id: int,
    decision: Literal["approved", "denied"],
    response_message: str,
    minutes: int = 15,
    ip: str | None = None,
) -> ChildRequest:
    """Flush-only: the router commits status change, audit and optional command as one transaction."""
    req = db.get(ChildRequest, request_id)
    if req is None:
        raise not_found("Request")
    child_service.get_owned_child(db, parent_id, req.child_id)
    # Atomic pending -> resolved: of two concurrent resolves only one matches the WHERE.
    result = db.execute(
        update(ChildRequest)
        .where(ChildRequest.id == request_id, ChildRequest.status == RequestStatus.pending.value)
        .values(
            status=decision,
            resolved_at=clock.utcnow(),
            resolved_by_parent_id=parent_id,
            response_message=response_message,
        )
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise DomainError(409, "REQUEST_ALREADY_RESOLVED", "Request already resolved")
    db.refresh(req)
    audit_service.record(
        db,
        actor_type="parent",
        actor_id=parent_id,
        action="request.resolve",
        target_type="request",
        target_id=req.id,
        child_id=req.child_id,
        old={"status": RequestStatus.pending.value},
        new={"status": decision, "type": req.type, "response_message": response_message},
        ip=ip,
    )
    device = db.get(Device, req.device_id)
    # a revoked device can no longer fetch commands: still resolve the request, just skip the command
    if decision == "approved" and req.type == RequestType.extend_time.value and device and device.revoked_at is None:
        command_service.create_command(
            db,
            device_id=req.device_id,
            type=CommandType.extend_minutes,
            payload={"minutes": minutes},
            parent_id=parent_id,
            ip=ip,
        )
    return req
