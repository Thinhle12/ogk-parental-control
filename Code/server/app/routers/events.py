from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Device
from app.schemas.events import EventBatchIn, EventBatchOut
from app.security.rbac import require_device
from app.services import event_service

router = APIRouter(tags=["events"])


@router.post("/events", response_model=EventBatchOut)
def post_events(body: EventBatchIn, device: Device = Depends(require_device), db: Session = Depends(get_db)):
    result = event_service.ingest_events(db, device, body.events)
    db.commit()
    return result
