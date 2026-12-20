"""Thread-safe repository over the local SQLite database."""
from __future__ import annotations

import hashlib
import logging
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from ogk_shared import dpapi
from ogk_shared.enums import EventType

from ogk_agent.core.clock import ClockAnchor
from ogk_agent.core.usage import AppSession, EventDraft
from ogk_agent.store.db import connect

MAX_QUEUE_EVENTS = 50_000
MAX_QUEUE_AGE_DAYS = 30

log = logging.getLogger(__name__)
UNDECRYPTABLE_MSG = "stored device token cannot be decrypted; re-enroll this device"
_undecryptable_seen: set[str] = set()  # one ERROR per distinct stored blob per process
_undecryptable_lock = threading.Lock()


def _seal(token: str) -> str:
    """Machine-scope DPAPI: enroll runs as admin, the service as SYSTEM."""
    return dpapi.to_text(dpapi.protect(token.encode("utf-8"), machine=True))


def _unseal(stored: str) -> str:
    if not stored.startswith(dpapi.PREFIX):
        return stored  # legacy plaintext row, re-encrypted when the Store is opened
    try:
        return dpapi.unprotect(dpapi.from_text(stored)).decode("utf-8")
    except dpapi.DpapiError as exc:
        raise dpapi.DpapiError(
            "stored device token cannot be decrypted (database copied from another "
            "machine or corrupt); re-enroll this device"
        ) from exc


def _iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat()


def _dt(s: str | None) -> datetime | None:
    return None if s is None else datetime.fromisoformat(s).astimezone(timezone.utc)


@dataclass
class Device:
    server_url: str
    ca_path: str | None
    device_id: int
    child_id: int
    access_token: str
    refresh_token: str
    access_expires_at: datetime
    server_pubkey_b64: str
    enrolled_at: datetime
    state: str
    windows_user: str


@dataclass
class StoredPolicy:
    policy_id: int
    version: int
    rules_json: str
    signature: str


@dataclass
class UsageDay:
    used_sec: float = 0.0
    bonus_sec: int = 0
    override_until: datetime | None = None


@dataclass
class QueuedEvent:
    seq: int
    idempotency_key: str
    ts_utc: datetime
    type: EventType
    subject: str
    duration_sec: int | None
    policy_id: int | None

    def to_api(self) -> dict:
        return {
            "idempotency_key": self.idempotency_key,
            "ts": _iso(self.ts_utc),
            "type": str(self.type.value),
            "subject": self.subject,
            "duration_sec": self.duration_sec,
            "policy_id": self.policy_id,
        }


class Store:
    def __init__(self, path: Path):
        self._path = Path(path)
        self._local = threading.local()
        self._conn()  # create schema eagerly
        self._reencrypt_legacy_tokens()

    def _reencrypt_legacy_tokens(self) -> None:
        # One IMMEDIATE transaction: all-or-nothing, and a concurrent opener waits on busy_timeout.
        with self._tx() as c:
            r = c.execute("SELECT access_token, refresh_token FROM device WHERE id=1").fetchone()
            if r is None or all(t.startswith(dpapi.PREFIX) for t in r):
                return
            a, rt = (t if t.startswith(dpapi.PREFIX) else _seal(t) for t in r)
            c.execute("UPDATE device SET access_token=?, refresh_token=? WHERE id=1", (a, rt))

    def _conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "conn", None)
        if c is None:
            c = connect(self._path)
            self._local.conn = c
        return c

    @contextmanager
    def _tx(self):
        c = self._conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
        except BaseException:
            c.execute("ROLLBACK")
            raise
        else:
            c.execute("COMMIT")

    def close(self) -> None:
        """Close this thread's connection (reopened on next use)."""
        c = getattr(self._local, "conn", None)
        if c is not None:
            self._local.conn = None
            c.close()

    # device
    def get_device(self) -> Device | None:
        r = self._conn().execute(
            "SELECT server_url, ca_path, device_id, child_id, access_token, refresh_token,"
            " access_expires_at, server_pubkey_b64, enrolled_at, state, windows_user"
            " FROM device WHERE id=1"
        ).fetchone()
        if r is None:
            return None
        try:
            access, refresh, state = _unseal(r[4]), _unseal(r[5]), r[9]
        except dpapi.DpapiError:
            # DB copied from another machine, or corrupt: never raise (the service would
            # crash-loop). Read as unenrolled with no tokens, so nothing connects or enforces.
            key = hashlib.sha256(f"{r[4]}|{r[5]}".encode()).hexdigest()
            with _undecryptable_lock:
                first = key not in _undecryptable_seen
                _undecryptable_seen.add(key)
            if first:
                log.error(UNDECRYPTABLE_MSG)
            access, refresh, state = "", "", "unenrolled"
        return Device(r[0], r[1], r[2], r[3], access, refresh, _dt(r[6]), r[7], _dt(r[8]), state, r[10])

    def save_device(self, d: Device) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT OR REPLACE INTO device (id, server_url, ca_path, device_id, child_id,"
                " access_token, refresh_token, access_expires_at, server_pubkey_b64,"
                " enrolled_at, state, windows_user) VALUES (1,?,?,?,?,?,?,?,?,?,?,?)",
                (d.server_url, d.ca_path, d.device_id, d.child_id, _seal(d.access_token),
                 _seal(d.refresh_token), _iso(d.access_expires_at), d.server_pubkey_b64,
                 _iso(d.enrolled_at), d.state, d.windows_user),
            )

    def update_tokens(self, access: str, refresh: str, access_expires_at: datetime) -> None:
        with self._tx() as c:
            c.execute(
                "UPDATE device SET access_token=?, refresh_token=?, access_expires_at=? WHERE id=1",
                (_seal(access), _seal(refresh), _iso(access_expires_at)),
            )

    def set_device_state(self, state: str) -> None:
        with self._tx() as c:
            c.execute("UPDATE device SET state=? WHERE id=1", (state,))

    # policy
    def get_policy(self) -> StoredPolicy | None:
        r = self._conn().execute(
            "SELECT policy_id, version, rules_json, signature FROM policy"
            " ORDER BY version DESC LIMIT 1"
        ).fetchone()
        return None if r is None else StoredPolicy(*r)

    def save_policy(self, p: StoredPolicy) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT OR REPLACE INTO policy (version, policy_id, rules_json, signature,"
                " received_at) VALUES (?,?,?,?,?)",
                (p.version, p.policy_id, p.rules_json, p.signature,
                 _iso(datetime.now(timezone.utc))),
            )
            c.execute(
                "DELETE FROM policy WHERE version NOT IN"
                " (SELECT version FROM policy ORDER BY version DESC LIMIT 2)"
            )

    # usage
    def get_usage(self, local_date: date) -> UsageDay:
        r = self._conn().execute(
            "SELECT used_sec, bonus_sec, override_until FROM usage_day WHERE local_date=?",
            (local_date.isoformat(),),
        ).fetchone()
        if r is None:
            return UsageDay()
        return UsageDay(float(r[0]), int(r[1]), _dt(r[2]))

    def _ensure_day(self, c: sqlite3.Connection, local_date: date) -> str:
        k = local_date.isoformat()
        c.execute("INSERT OR IGNORE INTO usage_day (local_date) VALUES (?)", (k,))
        return k

    def add_used(self, local_date: date, sec: float) -> None:
        with self._tx() as c:
            k = self._ensure_day(c, local_date)
            c.execute("UPDATE usage_day SET used_sec = used_sec + ? WHERE local_date=?", (sec, k))

    def add_bonus(self, local_date: date, sec: int) -> None:
        with self._tx() as c:
            k = self._ensure_day(c, local_date)
            c.execute("UPDATE usage_day SET bonus_sec = bonus_sec + ? WHERE local_date=?", (sec, k))

    def clear_bonus(self, local_date: date) -> None:
        with self._tx() as c:
            k = self._ensure_day(c, local_date)
            c.execute("UPDATE usage_day SET bonus_sec=0 WHERE local_date=?", (k,))

    def set_override(self, local_date: date, until: datetime | None) -> None:
        with self._tx() as c:
            k = self._ensure_day(c, local_date)
            c.execute(
                "UPDATE usage_day SET override_until=? WHERE local_date=?",
                (None if until is None else _iso(until), k),
            )

    # warnings
    def load_warnings(self, local_date: date) -> set[tuple[date, int]]:
        rows = self._conn().execute(
            "SELECT minutes FROM warnings_sent WHERE local_date=?", (local_date.isoformat(),)
        ).fetchall()
        return {(local_date, int(r[0])) for r in rows}

    def add_warning(self, local_date: date, minutes: int) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT OR IGNORE INTO warnings_sent (local_date, minutes) VALUES (?,?)",
                (local_date.isoformat(), minutes),
            )

    # event queue
    def enqueue(self, draft: EventDraft, device_id: int, policy_id: int | None) -> None:
        ts = _iso(draft.ts)
        typ = str(draft.type.value)
        with self._tx() as c:
            cur = c.execute(
                "INSERT INTO event_queue (ts_utc, type, subject, duration_sec, policy_id)"
                " VALUES (?,?,?,?,?)",
                (ts, typ, draft.subject, draft.duration_sec, policy_id),
            )
            seq = cur.lastrowid
            key = hashlib.sha256(f"{device_id}|{typ}|{draft.subject}|{ts}|{seq}".encode()).hexdigest()
            c.execute("UPDATE event_queue SET idempotency_key=? WHERE seq=?", (key, seq))

    def peek_events(self, limit: int = 500) -> list[QueuedEvent]:
        rows = self._conn().execute(
            "SELECT seq, idempotency_key, ts_utc, type, subject, duration_sec, policy_id"
            " FROM event_queue ORDER BY seq LIMIT ?", (limit,)
        ).fetchall()
        return [QueuedEvent(r[0], r[1], _dt(r[2]), EventType(r[3]), r[4], r[5], r[6]) for r in rows]

    def delete_events(self, seqs) -> None:
        seqs = list(seqs)
        if not seqs:
            return
        with self._tx() as c:
            c.executemany("DELETE FROM event_queue WHERE seq=?", [(s,) for s in seqs])

    def trim_queue(self, now_utc: datetime) -> None:
        cutoff = _iso(now_utc - timedelta(days=MAX_QUEUE_AGE_DAYS))
        with self._tx() as c:
            c.execute("DELETE FROM event_queue WHERE ts_utc < ?", (cutoff,))
            count = c.execute("SELECT COUNT(*) FROM event_queue").fetchone()[0]
            excess = count - MAX_QUEUE_EVENTS
            if excess <= 0:
                return
            c.execute(
                "DELETE FROM event_queue WHERE seq IN (SELECT seq FROM event_queue"
                " WHERE type=? ORDER BY seq LIMIT ?)",
                (EventType.app_start.value, excess),
            )
            count = c.execute("SELECT COUNT(*) FROM event_queue").fetchone()[0]
            excess = count - MAX_QUEUE_EVENTS
            if excess > 0:
                c.execute(
                    "DELETE FROM event_queue WHERE seq IN (SELECT seq FROM event_queue"
                    " ORDER BY seq LIMIT ?)", (excess,),
                )

    # app session
    def get_app_session(self) -> AppSession | None:
        r = self._conn().execute(
            "SELECT fg_process, started_ts, active_sec FROM app_session WHERE id=1"
        ).fetchone()
        return None if r is None else AppSession(r[0], _dt(r[1]), float(r[2]))

    def set_app_session(self, s: AppSession | None) -> None:
        with self._tx() as c:
            if s is None:
                c.execute("DELETE FROM app_session WHERE id=1")
            else:
                c.execute(
                    "INSERT OR REPLACE INTO app_session (id, fg_process, started_ts, active_sec)"
                    " VALUES (1,?,?,?)", (s.fg_process, _iso(s.started_ts), s.active_sec),
                )

    # commands
    def command_applied(self, cid: str) -> bool:
        return self._conn().execute(
            "SELECT 1 FROM applied_commands WHERE command_id=?", (cid,)
        ).fetchone() is not None

    def mark_command_applied(self, cid: str) -> bool:
        with self._tx() as c:
            cur = c.execute(
                "INSERT OR IGNORE INTO applied_commands (command_id, applied_at) VALUES (?,?)",
                (cid, _iso(datetime.now(timezone.utc))),
            )
            return cur.rowcount == 1

    def unmark_command_applied(self, cid: str) -> None:
        """Undo :meth:`mark_command_applied` when applying the command failed."""
        with self._tx() as c:
            c.execute("DELETE FROM applied_commands WHERE command_id=?", (cid,))

    # clock anchor
    def get_anchor(self) -> ClockAnchor | None:
        r = self._conn().execute(
            "SELECT server_time, monotonic_at_sync, boot_id, last_trusted_now"
            " FROM clock_anchor WHERE id=1"
        ).fetchone()
        return None if r is None else ClockAnchor(_dt(r[0]), float(r[1]), r[2], _dt(r[3]))

    def save_anchor(self, a: ClockAnchor) -> None:
        with self._tx() as c:
            c.execute(
                "INSERT OR REPLACE INTO clock_anchor (id, server_time, monotonic_at_sync,"
                " boot_id, last_trusted_now) VALUES (1,?,?,?,?)",
                (_iso(a.server_time), a.monotonic_at_sync, a.boot_id, _iso(a.last_trusted_now)),
            )

    # state
    def get_state(self, key: str, default: str | None = None) -> str | None:
        r = self._conn().execute("SELECT value FROM agent_state WHERE key=?", (key,)).fetchone()
        return default if r is None else r[0]

    def set_state(self, key: str, value: str) -> None:
        with self._tx() as c:
            c.execute("INSERT OR REPLACE INTO agent_state (key, value) VALUES (?,?)", (key, value))

    def erase_cache(self) -> None:
        with self._tx() as c:
            c.execute("DELETE FROM event_queue")
            c.execute("DELETE FROM app_session")
