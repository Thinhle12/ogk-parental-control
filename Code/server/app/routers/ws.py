import asyncio
import json
import logging
from datetime import datetime

from fastapi import APIRouter, WebSocket
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from starlette.concurrency import run_in_threadpool

from app import clock
from app.errors import DomainError
from app.models import Device, DeviceToken
from app.realtime import CLOSE_REVOKED, CLOSE_UNAUTHORIZED, Connection, ConnectionHub, command_message
from app.security.rbac import bearer_token
from app.security.tokens import authenticate_access_token, hash_token
from app.services import command_service
from app.services.heartbeat_service import pending_commands

log = logging.getLogger(__name__)

CLOSE_INTERNAL_ERROR = 1011

router = APIRouter(tags=["realtime"])

# DB work below runs in the threadpool, each call with its own short-lived session.


def _authenticate(session_factory: sessionmaker[Session], token: str) -> tuple[int, datetime]:
    with session_factory() as db:
        device = authenticate_access_token(db, token)
        expires_at = db.scalar(
            select(DeviceToken.access_expires_at).where(DeviceToken.access_token_hash == hash_token(token))
        )
        return device.id, expires_at


def _pending_messages(session_factory: sessionmaker[Session], device_id: int) -> list[dict] | None:
    """Commands to push on connect, marked delivered; None if the device was revoked meanwhile."""
    with session_factory() as db:
        device = db.get(Device, device_id)
        if device is None or device.revoked_at is not None:
            return None
        now = clock.utcnow()
        pending = pending_commands(db, device_id)
        for c in pending:
            if c.delivered_at is None:
                c.delivered_at = now
        db.commit()
        return [command_message(c) for c in pending]


def _ack(session_factory: sessionmaker[Session], device_id: int, command_id: int) -> None:
    with session_factory() as db:
        try:
            command_service.ack_command(db, device_id, command_id)
        except DomainError:
            pass  # unknown or another device's command: ignore, like a stale ack


async def _expire_at(conn: Connection, expires_at: datetime) -> None:
    await asyncio.sleep(max(0.0, (expires_at - clock.utcnow()).total_seconds()))
    log.info("ws device %s: access token expired", conn.device_id)
    await conn.close(CLOSE_UNAUTHORIZED)


def _ack_id(text: str | None) -> int | None:
    try:
        msg = json.loads(text or "")
    except ValueError:
        return None
    if not isinstance(msg, dict) or msg.get("type") != "ack":
        return None
    cid = msg.get("id")
    return cid if isinstance(cid, int) and not isinstance(cid, bool) else None


@router.websocket("/ws/device")
async def device_socket(websocket: WebSocket):
    session_factory = websocket.app.state.SessionLocal
    hub: ConnectionHub = websocket.app.state.hub
    token = bearer_token(websocket.headers)
    code = CLOSE_UNAUTHORIZED
    auth = None
    if token is not None:
        try:
            auth = await run_in_threadpool(_authenticate, session_factory, token)
        except DomainError as exc:
            code = CLOSE_REVOKED if exc.error_code == "DEVICE_REVOKED" else CLOSE_UNAUTHORIZED
    # Accept, then close at once: a close before accept turns into a bare HTTP 403 and the client
    # would never see the 4401/4403 code. Nothing is sent or read on a rejected socket.
    await websocket.accept()
    if auth is None:
        await websocket.close(code)
        return
    device_id, expires_at = auth

    conn = await hub.register(device_id, websocket)
    log.info("ws device %s: connected", device_id)
    timer = asyncio.create_task(_expire_at(conn, expires_at))
    try:
        # registered first, queried second: a command created in between is sent twice (never lost),
        # and a revoke racing this handshake still ends in 4403 (its hub.close may have found nothing)
        messages = await run_in_threadpool(_pending_messages, session_factory, device_id)
        if messages is None:
            await conn.close(CLOSE_REVOKED)
            return
        for message in messages:
            await conn.send(message)
        while True:
            event = await websocket.receive()
            if event["type"] == "websocket.disconnect":
                break
            command_id = _ack_id(event.get("text"))
            if command_id is not None:
                await run_in_threadpool(_ack, session_factory, device_id, command_id)
    except Exception:
        log.warning("ws device %s: handler failed", device_id, exc_info=True)
        await conn.close(CLOSE_INTERNAL_ERROR)  # no-op if already closed; never raises
    finally:
        timer.cancel()
        hub.unregister(conn)
        conn.closed = True
        log.info("ws device %s: disconnected", device_id)
