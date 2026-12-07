"""SQLite connection and schema."""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS device (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    server_url TEXT NOT NULL, ca_path TEXT, device_id INTEGER NOT NULL,
    child_id INTEGER NOT NULL, access_token TEXT NOT NULL, refresh_token TEXT NOT NULL,
    access_expires_at TEXT NOT NULL, server_pubkey_b64 TEXT NOT NULL,
    enrolled_at TEXT NOT NULL, state TEXT NOT NULL, windows_user TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS policy (
    version INTEGER PRIMARY KEY, policy_id INTEGER NOT NULL,
    rules_json TEXT NOT NULL, signature TEXT NOT NULL, received_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS usage_day (
    local_date TEXT PRIMARY KEY, used_sec REAL NOT NULL DEFAULT 0,
    bonus_sec INTEGER NOT NULL DEFAULT 0, override_until TEXT
);
CREATE TABLE IF NOT EXISTS warnings_sent (
    local_date TEXT NOT NULL, minutes INTEGER NOT NULL,
    PRIMARY KEY (local_date, minutes)
);
CREATE TABLE IF NOT EXISTS event_queue (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, idempotency_key TEXT NOT NULL DEFAULT '',
    ts_utc TEXT NOT NULL, type TEXT NOT NULL, subject TEXT NOT NULL,
    duration_sec INTEGER, policy_id INTEGER
);
CREATE TABLE IF NOT EXISTS app_session (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    fg_process TEXT NOT NULL, started_ts TEXT NOT NULL, active_sec REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS applied_commands (
    command_id TEXT PRIMARY KEY, applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS clock_anchor (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    server_time TEXT NOT NULL, monotonic_at_sync REAL NOT NULL,
    boot_id TEXT NOT NULL, last_trusted_now TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS agent_state (key TEXT PRIMARY KEY, value TEXT);
"""


def connect(path: Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn
