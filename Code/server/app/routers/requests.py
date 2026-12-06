from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Device, Parent
from app.schemas.requests import RequestCreate, RequestCreated, RequestOut, RequestResolve
from app.security.rbac import client_ip, require_device, require_parent, require_reader
from app.services import request_service
from ogk_shared.enums import RequestStatus

router = APIRouter(prefix="/requests", tags=["requests"])


@router.post("", status_code=201, response_model=RequestCreated)
def create_request(body: RequestCreate, device: Device = Depends(require_device), db: Session = Depends(get_db)):
    req = request_service.create_request(db, device, body.type, body.message)
    db.commit()
    return req


@router.get("", response_model=list[RequestOut])
def list_requests(
    child_id: int,
    status: RequestStatus | None = None,
    _: int = Depends(require_reader),
    db: Session = Depends(get_db),
):
    return request_service.list_requests(db, None, child_id, status)


@router.post("/{request_id}/resolve", response_model=RequestOut)
def resolve_request(
    request_id: int,
    body: RequestResolve,
    request: Request,
    parent: Parent = Depends(require_parent),
    db: Session = Depends(get_db),
):
    req = request_service.resolve_request(
        db, parent.id, request_id, body.decision, body.response_message, body.minutes, client_ip(request)
    )
    db.commit()
    return req
