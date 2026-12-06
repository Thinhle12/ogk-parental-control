import asyncio
import logging
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app import clock
from app.models import Device, Event
from app.services import audit_service, child_service, command_service
from ogk_shared.enums import CommandType

log = logging.getLogger(__name__)


def erase_child_data(db: Session, parent_id: int, child_id: int, ip: str | None) -> int:
    """Flush-only: audit row (count only) is written BEFORE the delete; the caller commits it all at once."""
    child_service.get_owned_child(db, parent_id, child_id)
    count = db.scalar(select(func.count()).select_from(Event).where(Event.child_id == child_id)) or 0
    audit_service.record(
        db, actor_type="parent", actor_id=parent_id, action="child.erase_data", target_type="child",
        target_id=child_id, child_id=child_id, old=None, new={"deleted_events": count}, ip=ip,
    )
    db.execute(delete(Event).where(Event.child_id == child_id))
    device_ids = db.scalars(
        select(Device.id).where(Device.child_id == child_id, Device.revoked_at.is_(None)).order_by(Device.id)
    ).all()
    for device_id in device_ids:
        command_service.create_command(
            db, device_id=device_id, type=CommandType.erase_cache, payload=None, parent_id=parent_id, ip=ip
        )
    return count


def purge_old_events(db: Session, days: int = 90, now=None) -> int:
    cutoff = (now or clock.utcnow()) - timedelta(days=days)
    result = db.execute(delete(Event).where(Event.ts < cutoff))
    db.commit()
    return result.rowcount


def _purge_once(session_factory, days: int) -> int:
    with session_factory() as db:
        return purge_old_events(db, days)


async def retention_loop(session_factory, days: int, interval_sec: float = 86400) -> None:
    """Runs forever; errors are logged and swallowed, cancellation propagates for a clean shutdown."""
    while True:
        try:
            deleted = await asyncio.to_thread(_purge_once, session_factory, days)
            if deleted:
                log.info("retention purged %d events", deleted)
        except Exception:
            log.exception("retention purge failed")
        await asyncio.sleep(interval_sec)
