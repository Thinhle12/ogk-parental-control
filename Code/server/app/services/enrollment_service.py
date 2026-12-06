import hashlib
import secrets
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import clock
from app.errors import DomainError, not_found
from app.models import Child, Device, PairingCode
from app.security.tokens import issue_device_tokens, revoke_device_tokens
from app.services import audit_service
from app.services import child_service
from app.services.child_service import get_owned_child

CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no 0/O/1/I
CODE_LENGTH = 8
CODE_TTL = timedelta(minutes=10)


def _generate_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normalize_code(raw: str) -> str:
    return "".join(ch for ch in raw.upper() if not ch.isspace() and ch != "-")


def create_pairing_code(db: Session, parent_id: int, child_id: int | None, ip: str | None) -> PairingCode:
    if child_id is not None:
        get_owned_child(db, parent_id, child_id)
    # codes stay unique forever (used/expired rows included), so retry on collision
    for _ in range(10):
        code = _generate_code()
        if db.scalar(select(PairingCode.id).where(PairingCode.code == code)) is None:
            break
    else:
        raise DomainError(500, "INTERNAL_ERROR", "Could not generate pairing code")
    row = PairingCode(parent_id=parent_id, child_id=child_id, code=code, expires_at=clock.utcnow() + CODE_TTL)
    db.add(row)
    db.commit()
    return row


def claim(
    db: Session,
    code: str,
    fingerprint: str,
    device_name: str,
    child_name: str | None,
    birth_year: int | None,
) -> tuple[Device, str, str]:
    row = db.scalar(select(PairingCode).where(PairingCode.code == normalize_code(code)))
    if row is None:
        raise DomainError(404, "PAIRING_CODE_INVALID", "Pairing code is invalid")
    if row.used_at is not None:
        raise DomainError(409, "PAIRING_CODE_USED", "Pairing code already used")
    now = clock.utcnow()
    if row.expires_at <= now:
        raise DomainError(410, "PAIRING_CODE_EXPIRED", "Pairing code expired")
    if row.child_id is None and (not child_name or birth_year is None):
        raise DomainError(422, "CHILD_INFO_REQUIRED", "child_name and birth_year are required for this code")
    # single-use: claim the code atomically before creating anything
    claimed = db.execute(
        update(PairingCode).where(PairingCode.id == row.id, PairingCode.used_at.is_(None)).values(used_at=now)
    )
    if claimed.rowcount != 1:
        db.rollback()
        raise DomainError(409, "PAIRING_CODE_USED", "Pairing code already used")
    child_id = row.child_id
    if child_id is None:
        child = child_service.add_child(db, row.parent_id, child_name, birth_year, None)
        child_id = child.id
    device = Device(
        child_id=child_id,
        name=device_name,
        fingerprint_hash=hashlib.sha256(fingerprint.encode()).hexdigest(),
    )
    db.add(device)
    db.flush()
    # parental consent record (Decree 13/2023): the parent who created the code authorises this enrolment
    audit_service.record(
        db,
        actor_type="parent",
        actor_id=row.parent_id,
        action="device.enroll",
        target_type="device",
        target_id=device.id,
        child_id=child_id,
        old=None,
        new={"device_name": device_name, "pairing_code_id": row.id},
        ip=None,
    )
    access, refresh, _ = issue_device_tokens(db, device.id, commit=False)
    db.commit()
    return device, access, refresh


def get_owned_device(db: Session, parent_id: int, device_id: int) -> Device:
    device = db.scalar(
        select(Device).join(Child, Child.id == Device.child_id).where(Device.id == device_id, Child.parent_id == parent_id)
    )
    if device is None:
        raise not_found("Device")
    return device


def list_devices(db: Session, child_id: int) -> list[Device]:
    """Ownership of child_id is checked by the caller."""
    return list(db.scalars(select(Device).where(Device.child_id == child_id).order_by(Device.id)))


def revoke_device(db: Session, parent_id: int, device_id: int, ip: str | None) -> None:
    device = get_owned_device(db, parent_id, device_id)
    if device.revoked_at is None:
        device.revoked_at = clock.utcnow()
        audit_service.record(
            db,
            actor_type="parent",
            actor_id=parent_id,
            action="device.revoke",
            target_type="device",
            target_id=device.id,
            child_id=device.child_id,
            old=None,
            new={"revoked": True},
            ip=ip,
        )
    revoke_device_tokens(db, device.id)  # commits everything above
