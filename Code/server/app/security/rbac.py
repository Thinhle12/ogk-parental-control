import secrets

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.errors import DomainError
from app.models import Parent
from app.security import sessions

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None


def _unauth() -> DomainError:
    return DomainError(401, "NOT_AUTHENTICATED", "Authentication required")


def require_parent(request: Request, db: Session = Depends(get_db)) -> Parent:
    token = request.cookies.get("session")
    if not token:
        raise _unauth()
    sess = sessions.get_active_session(db, token)
    if sess is None:
        raise _unauth()
    if request.method not in SAFE_METHODS:
        sent = request.headers.get("X-CSRF-Token", "")
        if not secrets.compare_digest(sent.encode(), sess.csrf_token.encode()):
            raise DomainError(403, "CSRF_FAILED", "CSRF token missing or invalid")
    parent = db.get(Parent, sess.parent_id)
    if parent is None:
        raise _unauth()
    return parent
