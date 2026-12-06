from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Device, Event, Policy
from app.schemas.events import EventIn


def ingest_events(db: Session, device: Device, events: list[EventIn]) -> dict:
    """Insert new events; keys already stored or repeated in the batch are skipped. Flushes only."""
    keys = [e.idempotency_key for e in events]
    seen = set(db.scalars(select(Event.idempotency_key).where(Event.idempotency_key.in_(keys))))
    policy_ids = {e.policy_id for e in events if e.policy_id is not None}
    valid_policies = set(
        db.scalars(select(Policy.id).where(Policy.id.in_(policy_ids), Policy.child_id == device.child_id))
    ) if policy_ids else set()

    accepted = duplicates = 0
    for e in events:
        if e.idempotency_key in seen:
            duplicates += 1
            continue
        seen.add(e.idempotency_key)
        row = Event(
            device_id=device.id,
            child_id=device.child_id,
            ts=e.ts,
            type=e.type.value,
            subject=e.subject,
            duration_sec=e.duration_sec,
            policy_id=e.policy_id if e.policy_id in valid_policies else None,
            idempotency_key=e.idempotency_key,
        )
        try:
            # NOTE: on SQLite (pysqlite) a SAVEPOINT after a SELECT commits per row on RELEASE, so a batch is not
            # all-or-nothing; acceptable because events are idempotent (the agent just resends).
            with db.begin_nested():  # savepoint: a concurrent insert of the same key only skips this row
                db.add(row)
                db.flush()
        except IntegrityError:
            duplicates += 1
            continue
        accepted += 1
    return {"accepted": accepted, "duplicates": duplicates}
