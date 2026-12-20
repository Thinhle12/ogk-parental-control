"""Line-delimited JSON protocol between the service and the session helper (spec 5.4).

Pure Python: shared by both ends of the pipe.
"""

from __future__ import annotations

import json
from typing import Any

PIPE_NAME = r"\\.\pipe\ogk-agent"
VERSION = 1
MAX_LINE_BYTES = 4096
MAX_IDLE_SEC = 10**7
MAX_FG_PROCESS_LEN = 260

SERVICE_TO_HELPER = {"state", "warn", "toast", "shutdown", "blocked", "today"}
HELPER_TO_SERVICE = {"hello", "report", "ack", "view_today", "child_request"}
_ALL_TYPES = SERVICE_TO_HELPER | HELPER_TO_SERVICE


class ProtocolError(ValueError):
    """A message that does not follow the pipe protocol."""


def encode(msg_type: str, **fields: Any) -> bytes:
    """One JSON line (UTF-8, ``\\n``-terminated) with ``v`` and ``type``."""
    if msg_type not in _ALL_TYPES:
        raise ProtocolError(f"unknown message type: {msg_type!r}")
    if "v" in fields or "type" in fields:
        raise ProtocolError("'v' and 'type' are reserved fields")
    if msg_type == "blocked":
        validate_blocked(fields)
    elif msg_type == "today":
        validate_today(fields)
    elif msg_type == "child_request":
        validate_child_request(fields)
    body = json.dumps(
        {"v": VERSION, "type": msg_type, **fields},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    if len(body) > MAX_LINE_BYTES:
        raise ProtocolError(f"message too long: {len(body)} bytes")
    return body + b"\n"


def decode(line: bytes, allowed: set[str]) -> dict:
    """Parse one line; raise ProtocolError unless it is a valid message of an allowed type."""
    body = line.rstrip(b"\r\n")
    if len(body) > MAX_LINE_BYTES:
        raise ProtocolError(f"line too long: {len(body)} bytes")
    try:
        msg = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError(f"invalid JSON line: {exc}") from None
    if not isinstance(msg, dict):
        raise ProtocolError("message is not a JSON object")
    v = msg.get("v")
    if type(v) is not int or v != VERSION:
        raise ProtocolError(f"unsupported protocol version: {v!r}")
    msg_type = msg.get("type")
    if not isinstance(msg_type, str) or msg_type not in allowed:
        raise ProtocolError(f"unexpected message type: {msg_type!r}")
    return msg


BLOCK_CATEGORIES = ("education", "entertainment", "social", "game", "restricted", "uncategorized")


def validate_blocked(msg: dict) -> tuple[str, str | None, bool]:
    """``(app file name or site domain, category or None, matched by file hash)`` from a ``blocked``
    message; ``site: true`` marks a domain the DNS filter blocked instead of an app that was closed."""
    app = msg.get("app")
    if not isinstance(app, str) or not 0 < len(app) <= MAX_FG_PROCESS_LEN:
        raise ProtocolError("invalid app")
    category = msg.get("category")
    if category is not None and category not in BLOCK_CATEGORIES:
        raise ProtocolError("invalid category")
    by_hash = msg.get("by_hash", False)
    if not isinstance(by_hash, bool):
        raise ProtocolError("invalid by_hash")
    if not isinstance(msg.get("site", False), bool):
        raise ProtocolError("invalid site")
    return app, category, by_hash


MAX_REQUEST_MESSAGE = 300
MAX_REQUEST_MINUTES = 240  # the server's own cap on a parent's grant
CHILD_REQUEST_KINDS = ("extend_time", "unblock_mistake")


def validate_child_request(msg: dict) -> tuple[str, int | None, str]:
    """``(kind, minutes, message)`` from a ``child_request`` message; minutes only for extend_time."""
    kind = msg.get("kind")
    if kind not in CHILD_REQUEST_KINDS:
        raise ProtocolError("invalid kind")
    message = msg.get("message")
    if not isinstance(message, str) or len(message) > MAX_REQUEST_MESSAGE:
        raise ProtocolError("invalid message")
    if kind == "unblock_mistake":
        return kind, None, message
    minutes = msg.get("minutes")
    if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= MAX_REQUEST_MINUTES:
        raise ProtocolError("invalid minutes")
    return kind, minutes, message


MAX_TODAY_ITEMS = 5
MAX_TODAY_NAME = 60


def _bounded_int(v, hi: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= hi:
        raise ProtocolError("invalid number")
    return v


def _pairs(v, kinds: tuple[type, ...], lens: tuple[int, ...]) -> list[list]:
    if not isinstance(v, list) or len(v) > MAX_TODAY_ITEMS:
        raise ProtocolError("invalid list")
    out = []
    for row in v:
        if not isinstance(row, list) or len(row) != len(kinds):
            raise ProtocolError("invalid row")
        for cell, kind, ln in zip(row, kinds, lens, strict=True):
            if kind is str and (not isinstance(cell, str) or len(cell) > ln):
                raise ProtocolError("invalid text")
            if kind is int:
                _bounded_int(cell, ln)
        out.append(list(row))
    return out


def validate_today(msg: dict) -> dict:
    """The child's 'today' data from the service, checked and normalised (never trusted as is)."""
    ok = msg.get("ok")
    if not isinstance(ok, bool):
        raise ProtocolError("invalid ok")
    if not ok:
        return {"ok": False}
    return {
        "ok": True,
        "total_sec": _bounded_int(msg.get("total_sec"), 86400 * 8),
        "blocked": _bounded_int(msg.get("blocked"), 10_000_000),
        "apps": _pairs(msg.get("apps"), (str, int), (MAX_TODAY_NAME, 86400 * 8)),
        "domains": _pairs(msg.get("domains"), (str, int), (MAX_TODAY_NAME, 10_000_000)),
        "audit": _pairs(msg.get("audit"), (str, str, str), (40, 20, MAX_TODAY_NAME)),
    }


def validate_report(msg: dict) -> tuple[int, str | None]:
    """Return ``(idle_sec, fg_process)`` from a ``report`` message, checking bounds."""
    idle = msg.get("idle_sec")
    if type(idle) is not int or not 0 <= idle <= MAX_IDLE_SEC:
        raise ProtocolError(f"invalid idle_sec: {idle!r}")
    fg = msg.get("fg_process")
    if fg is not None and (not isinstance(fg, str) or len(fg) > MAX_FG_PROCESS_LEN):
        raise ProtocolError("invalid fg_process")
    return idle, fg
