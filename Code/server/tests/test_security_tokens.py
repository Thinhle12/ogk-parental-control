import pytest

from app.errors import DomainError
from app.models import DeviceToken
from app.security.passwords import hash_password, verify_password
from app.security.tokens import (
    authenticate_access_token,
    hash_token,
    issue_device_tokens,
    revoke_device_tokens,
    rotate_refresh_token,
)


def test_password_hash_is_argon2id():
    assert hash_password("x" * 10).startswith("$argon2id$")


def test_verify_password_wrong():
    assert not verify_password("wrong-pass-1", hash_password("right-pass-1"))


def test_verify_password_right():
    assert verify_password("right-pass-1", hash_password("right-pass-1"))


def test_token_stored_hashed(db, device):
    a, r, row = issue_device_tokens(db, device.id)
    assert row.access_token_hash == hash_token(a)
    assert row.refresh_token_hash == hash_token(r)
    assert a not in (row.access_token_hash, row.refresh_token_hash)
    assert r not in (row.access_token_hash, row.refresh_token_hash)


def test_access_expires_after_15_min(db, device, frozen_now):
    a, _, _ = issue_device_tokens(db, device.id)
    frozen_now.advance(minutes=14, seconds=59)
    assert authenticate_access_token(db, a).id == device.id
    frozen_now.advance(seconds=2)
    with pytest.raises(DomainError) as e:
        authenticate_access_token(db, a)
    assert (e.value.status, e.value.error_code) == (401, "TOKEN_EXPIRED")


def test_unknown_token_invalid(db, device):
    with pytest.raises(DomainError) as e:
        authenticate_access_token(db, "nope")
    assert (e.value.status, e.value.error_code) == (401, "TOKEN_INVALID")


def test_refresh_rotates_and_old_rejected(db, device):
    a, r, _ = issue_device_tokens(db, device.id)
    a2, r2 = rotate_refresh_token(db, r)
    with pytest.raises(DomainError) as e:
        rotate_refresh_token(db, r)
    assert e.value.error_code == "TOKEN_INVALID"
    assert authenticate_access_token(db, a2).id == device.id
    with pytest.raises(DomainError):
        authenticate_access_token(db, a)


def test_refresh_claim_is_atomic(db, device, client):
    from sqlalchemy import select, update

    from app import clock
    from app.models import DeviceToken

    _, r, _ = issue_device_tokens(db, device.id)
    row = db.scalar(select(DeviceToken).where(DeviceToken.refresh_token_hash == hash_token(r)))
    assert row.revoked_at is None  # stale snapshot held by this session
    other = client.app.state.SessionLocal()
    other.execute(update(DeviceToken).where(DeviceToken.id == row.id).values(revoked_at=clock.utcnow()))
    other.commit()
    other.close()
    with pytest.raises(DomainError) as e:
        rotate_refresh_token(db, r)
    assert (e.value.status, e.value.error_code) == (401, "TOKEN_INVALID")


def test_refresh_expires_after_30_days(db, device, frozen_now):
    _, r, _ = issue_device_tokens(db, device.id)
    frozen_now.advance(days=29, hours=23)
    a2, r2 = rotate_refresh_token(db, r)
    frozen_now.advance(days=30, seconds=1)
    with pytest.raises(DomainError) as e:
        rotate_refresh_token(db, r2)
    assert (e.value.status, e.value.error_code) == (401, "TOKEN_INVALID")


def test_revoked_device_rejected(db, device):
    a, _, _ = issue_device_tokens(db, device.id)
    from app import clock

    device.revoked_at = clock.utcnow()
    db.commit()
    with pytest.raises(DomainError) as e:
        authenticate_access_token(db, a)
    assert (e.value.status, e.value.error_code) == (401, "DEVICE_REVOKED")


def test_revoke_device_tokens(db, device):
    a, r, _ = issue_device_tokens(db, device.id)
    revoke_device_tokens(db, device.id)
    with pytest.raises(DomainError):
        authenticate_access_token(db, a)
    with pytest.raises(DomainError):
        rotate_refresh_token(db, r)
    assert db.query(DeviceToken).filter_by(revoked_at=None).count() == 0
