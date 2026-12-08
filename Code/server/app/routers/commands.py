from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import Device, Parent
from app.schemas.commands import CommandCreate, CommandCreated
from app.security.rbac import client_ip, get_owned_device, require_device, require_parent
from app.services import command_service
from ogk_shared.enums import CommandType

router = APIRouter(prefix="/commands", tags=["commands"])


@router.post("", status_code=201, response_model=CommandCreated)
def create_command(
    body: CommandCreate, request: Request, parent: Parent = Depends(require_parent), db: Session = Depends(get_db)
):
    device = get_owned_device(db, parent.id, body.device_id)
    cmd = command_service.create_command(
        db,
        device_id=device.id,
        type=CommandType(body.type),
        payload=body.payload,
        parent_id=parent.id,
        ip=client_ip(request),
    )
    db.commit()
    request.app.state.hub.notify_command(device.id, cmd)  # non-blocking; the heartbeat delivers it anyway
    return {"id": cmd.id}


@router.post("/{command_id}/ack", status_code=204)
def ack_command(command_id: int, device: Device = Depends(require_device), db: Session = Depends(get_db)):
    command_service.ack_command(db, device.id, command_id)
    return Response(status_code=204)
