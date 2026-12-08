"""In-process registry of device WebSocket connections (one per device; single Server worker).

Sync routes run in a threadpool, the sockets live on an event loop. Each connection remembers the loop
it was accepted on; `notify_*` and `close` hand a coroutine to that loop with
`asyncio.run_coroutine_threadsafe` and return at once. They never block the request and never raise:
the heartbeat delivers everything anyway, so a lost push only costs latency.
"""

import asyncio
import logging
import threading
from collections.abc import Coroutine
from typing import Any

from starlette.websockets import WebSocket

from app.models import Command
from app.schemas.common import _to_utc_z
from app.services.heartbeat_service import command_payload

log = logging.getLogger(__name__)

PROTOCOL_VERSION = 1
# Keepalive is done with WebSocket protocol ping/pong by the server library (uvicorn's
# --ws-ping-interval / --ws-ping-timeout, both 20 s by default): a peer that does not answer is dropped.
PING_INTERVAL_SEC = 20.0
PING_TIMEOUT_SEC = 20.0

CLOSE_REPLACED = 4000
CLOSE_UNAUTHORIZED = 4401
CLOSE_REVOKED = 4403


def command_message(c: Command) -> dict:
    p = command_payload(c)
    return {
        "v": PROTOCOL_VERSION,
        "type": "command",
        "id": p["id"],
        "command": p["type"],
        "payload": p["payload"],
        "created_at": _to_utc_z(p["created_at"]),
    }


def policy_changed_message(version: int) -> dict:
    return {"v": PROTOCOL_VERSION, "type": "policy_changed", "version": version}


class Connection:
    """One accepted socket. All sends are serialised and swallow errors; close is idempotent."""

    def __init__(self, device_id: int, websocket: WebSocket, loop: asyncio.AbstractEventLoop):
        self.device_id = device_id
        self.websocket = websocket
        self.loop = loop
        self.closed = False
        self._send_lock = asyncio.Lock()

    async def send(self, message: dict) -> bool:
        async with self._send_lock:
            if self.closed:
                return False
            try:
                await self.websocket.send_json(message)
                return True
            except Exception:
                log.debug("ws send to device %s failed", self.device_id, exc_info=True)
                return False

    async def close(self, code: int) -> None:
        async with self._send_lock:
            if self.closed:
                return
            self.closed = True
            try:
                await self.websocket.close(code)
            except Exception:
                log.debug("ws close of device %s failed", self.device_id, exc_info=True)

    def submit(self, coro: Coroutine[Any, Any, Any]) -> None:
        """Schedule `coro` on this connection's loop from any thread; never blocks, never raises."""
        try:
            if self.loop.is_closed():
                raise RuntimeError("event loop closed")
            asyncio.run_coroutine_threadsafe(coro, self.loop)
        except Exception:
            coro.close()  # not scheduled: close it so it is not reported as never awaited
            log.debug("ws scheduling for device %s failed", self.device_id, exc_info=True)


class ConnectionHub:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._conns: dict[int, Connection] = {}

    # --- called on the event loop by the WebSocket handler ---

    async def register(self, device_id: int, websocket: WebSocket) -> Connection:
        """Make `websocket` the device's connection; an older one is closed with 4000."""
        conn = Connection(device_id, websocket, asyncio.get_running_loop())
        with self._lock:
            old = self._conns.get(device_id)
            self._conns[device_id] = conn
        if old is not None:
            log.info("ws device %s: replaced by a new connection", device_id)
            if old.loop is conn.loop:
                await old.close(CLOSE_REPLACED)
            else:
                old.submit(old.close(CLOSE_REPLACED))
        return conn

    def unregister(self, conn: Connection) -> None:
        with self._lock:
            if self._conns.get(conn.device_id) is conn:
                del self._conns[conn.device_id]

    # --- safe to call from any thread (sync routes) ---

    def current(self, device_id: int) -> Connection | None:
        with self._lock:
            return self._conns.get(device_id)

    def is_connected(self, device_id: int) -> bool:
        conn = self.current(device_id)
        return conn is not None and not conn.closed

    def send(self, device_id: int, message: dict) -> None:
        try:
            conn = self.current(device_id)
            if conn is not None:
                conn.submit(conn.send(message))
        except Exception:
            log.debug("ws notify of device %s failed", device_id, exc_info=True)

    def notify_command(self, device_id: int, command: Command) -> None:
        try:
            message = command_message(command)
        except Exception:
            log.debug("ws command message for device %s failed", device_id, exc_info=True)
            return
        self.send(device_id, message)

    def notify_policy_changed(self, device_id: int, version: int) -> None:
        self.send(device_id, policy_changed_message(version))

    def close(self, device_id: int, code: int) -> None:
        try:
            conn = self.current(device_id)
            if conn is not None:
                conn.submit(conn.close(code))
        except Exception:
            log.debug("ws close of device %s failed", device_id, exc_info=True)
