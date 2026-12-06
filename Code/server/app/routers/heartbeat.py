from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Device
from app.schemas.heartbeat import HeartbeatIn, HeartbeatOut
from app.security.rbac import require_device
from app.services import heartbeat_service

router = APIRouter(tags=["heartbeat"])


@router.post("/heartbeat", response_model=HeartbeatOut)
def heartbeat(body: HeartbeatIn, device: Device = Depends(require_device), db: Session = Depends(get_db)):
    return heartbeat_service.heartbeat(db, device, body.policy_version, body.quota_used_today_sec, body.status)
