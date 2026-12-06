from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Parent
from app.schemas.children import ChildCreate, ChildOut
from app.security.rbac import client_ip, require_parent
from app.services import child_service, retention_service

router = APIRouter(prefix="/children", tags=["children"])


@router.post("", status_code=201, response_model=ChildOut)
def create_child(
    body: ChildCreate, request: Request, parent: Parent = Depends(require_parent), db: Session = Depends(get_db)
):
    return child_service.create_child(db, parent.id, body.name, body.birth_year, client_ip(request))


@router.get("", response_model=list[ChildOut])
def list_children(parent: Parent = Depends(require_parent), db: Session = Depends(get_db)):
    return child_service.list_children(db, parent.id)


@router.post("/{child_id}/erase-data")
def erase_data(child_id: int, request: Request, parent: Parent = Depends(require_parent), db: Session = Depends(get_db)):
    deleted = retention_service.erase_child_data(db, parent.id, child_id, client_ip(request))
    db.commit()
    return {"deleted_events": deleted}
