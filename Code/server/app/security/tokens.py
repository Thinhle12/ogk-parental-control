import hashlib
import secrets
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app import clock
from app.errors import DomainError
from app.models import Device, DeviceToken

ACCESS_TTL = timedelta(minutes=15)
REFRESH_TTL = timedelta(days=30)


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _invalid() -> DomainError:
    return DomainError(401, "TOKEN_INVALID", "Token is invalid")


def issue_device_tokens(db: Session, device_id: int, commit: bool = True) -> tuple[str, str, DeviceToken]:
    access, refresh = generate_token(), generate_token()
    now = clock.utcnow()
    row = DeviceToken(
        device_id=device_id,
        access_token_hash=hash_token(access),
        refresh_token_hash=hash_token(refresh),
        access_expires_at=now + ACCESS_TTL,
        refresh_expires_at=now + REFRESH_TTL,
    )
    db.add(row)
    if commit:
        db.commit()
    else:
        db.flush()
    return access, refresh, row


def authenticate_access_token(db: Session, token: str) -> Device:
    row = db.scalar(select(DeviceToken).where(DeviceToken.access_token_hash == hash_token(token)))
    if row is None:
        raise _invalid()
    device = db.get(Device, row.device_id)
    if device is None:
        raise _invalid()
    # checked before the token's own revocation: revoking a device also revokes its tokens
    if device.revoked_at is not None:
        raise DomainError(401, "DEVICE_REVOKED", "Device has been revoked")
    if row.revoked_at is not None:
        raise _invalid()
    if row.access_expires_at <= clock.utcnow():
        raise DomainError(401, "TOKEN_EXPIRED", "Access token expired")
    return device


def rotate_refresh_token(db: Session, refresh: str) -> tuple[str, str]:
    row = db.scalar(select(DeviceToken).where(DeviceToken.refresh_token_hash == hash_token(refresh)))
    now = clock.utcnow()
    if row is None or row.revoked_at is not None or row.refresh_expires_at <= now:
        raise _invalid()
    device = db.get(Device, row.device_id)
    if device is None or device.revoked_at is not None:
        raise DomainError(401, "DEVICE_REVOKED", "Device has been revoked")
    try:
        claimed = db.execute(
            update(DeviceToken)
            .where(DeviceToken.id == row.id, DeviceToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
    except OperationalError:  # SQLite: another request already changed the row since our read snapshot
        db.rollback()
        raise _invalid() from None
    if claimed.rowcount != 1:
        db.rollback()
        raise _invalid()
    access, new_refresh, _ = issue_device_tokens(db, row.device_id)
    return access, new_refresh


def revoke_device_tokens(db: Session, device_id: int) -> None:
    now = clock.utcnow()
    for row in db.scalars(
        select(DeviceToken).where(DeviceToken.device_id == device_id, DeviceToken.revoked_at.is_(None))
    ):
        row.revoked_at = now
    db.commit()
