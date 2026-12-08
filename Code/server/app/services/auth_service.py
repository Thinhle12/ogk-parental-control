import threading
import time
from collections import defaultdict, deque
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import clock
from app.errors import DomainError
from app.models import Parent
from app.security import sessions
from app.security.passwords import hash_password, verify_password

MIN_PASSWORD_LEN = 10
MAX_FAILURES = 5
LOCK_DURATION = timedelta(minutes=15)


class LoginRateLimiter:
    """In-memory sliding window per IP; every login attempt counts."""

    SWEEP_EVERY = 100

    def __init__(self, limit: int, window_sec: int = 900):
        self.limit = limit
        self.window = window_sec
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()
        self._calls = 0

    def check(self, ip: str) -> None:
        now = time.monotonic()
        with self._lock:
            self._calls += 1
            if self._calls % self.SWEEP_EVERY == 0:
                for key in list(self._hits):
                    q = self._hits[key]
                    while q and now - q[0] >= self.window:
                        q.popleft()
                    if not q:
                        del self._hits[key]
            hits = self._hits[ip]
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                if not hits:
                    del self._hits[ip]
                raise DomainError(429, "RATE_LIMITED", "Too many login attempts, try again later")
            hits.append(now)


def _normalize(email: str) -> str:
    return email.strip().lower()


def register(db: Session, email: str, password: str) -> Parent:
    email = _normalize(email)
    if len(password) < MIN_PASSWORD_LEN:
        raise DomainError(422, "PASSWORD_TOO_SHORT", f"Password must be at least {MIN_PASSWORD_LEN} characters")
    if db.scalar(select(Parent).where(Parent.email == email)) is not None:
        raise DomainError(409, "EMAIL_TAKEN", "Email already registered")
    parent = Parent(email=email, password_hash=hash_password(password))
    db.add(parent)
    db.commit()
    return parent


def set_role(db: Session, email: str, role: str) -> Parent:
    """Operator action (CLI with database access), never reachable from the network."""
    if role not in ("parent", "admin"):
        raise ValueError("role must be parent or admin")
    parent = db.scalar(select(Parent).where(Parent.email == _normalize(email)))
    if parent is None:
        raise LookupError("no such account")
    parent.role = role
    db.commit()
    return parent


def login(db: Session, email: str, password: str, ip: str | None) -> tuple[Parent, str, str]:
    invalid = DomainError(401, "INVALID_CREDENTIALS", "Invalid email or password")
    parent = db.scalar(select(Parent).where(Parent.email == _normalize(email)))
    if parent is None:
        raise invalid
    now = clock.utcnow()
    if parent.locked_until is not None and parent.locked_until > now:
        raise DomainError(423, "ACCOUNT_LOCKED", "Account temporarily locked")
    if not verify_password(password, parent.password_hash):
        parent.failed_login_count += 1
        if parent.failed_login_count >= MAX_FAILURES:
            parent.locked_until = now + LOCK_DURATION
            parent.failed_login_count = 0
        db.commit()
        raise invalid
    parent.failed_login_count = 0
    parent.locked_until = None
    db.commit()
    token, csrf = sessions.create_session(db, parent.id)
    return parent, token, csrf
