import secrets
from collections.abc import Mapping

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.database import get_db
from app.errors import DomainError, not_found
from app.models import Device, Parent
from app.security import sessions
from app.security.tokens import authenticate_access_token
from app.services.child_service import get_owned_child
from app.services.enrollment_service import get_owned_device  # noqa: F401  (re-exported)

SAFE_METHODS = {"GET", "HEAD"}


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


def require_admin(parent: Parent = Depends(require_parent)) -> Parent:
    """Role check on the server, not just hidden buttons: only ``admin`` accounts pass."""
    if parent.role != "admin":
        raise DomainError(403, "FORBIDDEN", "Admin role required")
    return parent


def bearer_token(headers: Mapping[str, str]) -> str | None:
    """The token of an `Authorization: Bearer <token>` header (HTTP or WebSocket), else None."""
    scheme, _, token = headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


def require_device(request: Request, db: Session = Depends(get_db)) -> Device:
    token = bearer_token(request.headers)
    if token is None:
        raise _unauth()
    return authenticate_access_token(db, token)


def require_reader(child_id: int, request: Request, db: Session = Depends(get_db)) -> int:
    """Read access to a child's data: the owning parent (cookie) or a device enrolled for that child (Bearer)."""
    if request.headers.get("Authorization", "").partition(" ")[0].lower() == "bearer":
        if require_device(request, db).child_id != child_id:
            raise not_found("Child")
    else:
        get_owned_child(db, require_parent(request, db).id, child_id)
    return child_id
