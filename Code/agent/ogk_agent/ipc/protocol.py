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

SERVICE_TO_HELPER = {"state", "warn", "toast", "shutdown", "blocked"}
HELPER_TO_SERVICE = {"hello", "report", "ack"}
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


def validate_blocked(msg: dict) -> str:
    """Return the blocked app's file name from a ``blocked`` message, checking bounds."""
    app = msg.get("app")
    if not isinstance(app, str) or not 0 < len(app) <= MAX_FG_PROCESS_LEN:
        raise ProtocolError("invalid app")
    return app


def validate_report(msg: dict) -> tuple[int, str | None]:
    """Return ``(idle_sec, fg_process)`` from a ``report`` message, checking bounds."""
    idle = msg.get("idle_sec")
    if type(idle) is not int or not 0 <= idle <= MAX_IDLE_SEC:
        raise ProtocolError(f"invalid idle_sec: {idle!r}")
    fg = msg.get("fg_process")
    if fg is not None and (not isinstance(fg, str) or len(fg) > MAX_FG_PROCESS_LEN):
        raise ProtocolError("invalid fg_process")
    return idle, fg
