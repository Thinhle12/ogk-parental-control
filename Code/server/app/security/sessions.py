from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import clock
from app.models import LoginSession
from app.security.tokens import generate_token, hash_token

SESSION_TTL = timedelta(hours=12)


def create_session(db: Session, parent_id: int) -> tuple[str, str]:
    token, csrf = generate_token(), generate_token()
    db.add(
        LoginSession(
            parent_id=parent_id,
            session_token_hash=hash_token(token),
            csrf_token=csrf,
            expires_at=clock.utcnow() + SESSION_TTL,
        )
    )
    db.commit()
    return token, csrf


def get_active_session(db: Session, token: str) -> LoginSession | None:
    row = db.scalar(select(LoginSession).where(LoginSession.session_token_hash == hash_token(token)))
    if row is None or row.revoked_at is not None or row.expires_at <= clock.utcnow():
        return None
    return row


def revoke_session(db: Session, token: str) -> None:
    row = db.scalar(select(LoginSession).where(LoginSession.session_token_hash == hash_token(token)))
    if row is not None and row.revoked_at is None:
        row.revoked_at = clock.utcnow()
        db.commit()
