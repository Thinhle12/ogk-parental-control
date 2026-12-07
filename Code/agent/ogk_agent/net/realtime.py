"""Realtime command channel: a WebSocket to ``/ws/device`` that pushes commands as they are made.

The heartbeat keeps delivering commands too; this channel only makes them arrive at once. Both go
through :func:`process_command`, so a command runs exactly once whichever channel brings it.

Wire format (JSON text frames, ``v`` = 1):
  server -> agent  ``{"v":1,"type":"command","id":..,"command":..,"payload":{..},"created_at":..}``
                   ``{"v":1,"type":"policy_changed","version":..}``
  agent -> server  ``{"v":1,"type":"ack","id":..}``
Close codes: 4401 token invalid/expired, 4403 device revoked, 4000 replaced by a newer connection.
"""
from __future__ import annotations

import json
import logging
import random
import ssl
import threading
import time
from collections.abc import Callable
from urllib.parse import urlsplit, urlunsplit

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

from ogk_agent.core.clock import TrustedClock
from ogk_agent.net.client import (
    CERT_MISMATCH_MSG, ApiError, DeviceRevoked, NetworkError, PendingCommand, Unenrolled,
    _is_cert_failure,
)
from ogk_agent.net.pinning import PinMissing
from ogk_agent.net.sync import process_command
from ogk_agent.store.repo import Store

log = logging.getLogger(__name__)
# The websockets library logs request headers (the Bearer token) at DEBUG: keep it above that.
_WS_LOG = logging.getLogger(__name__ + ".websockets")
_WS_LOG.setLevel(logging.INFO)

PROTOCOL_VERSION = 1
WS_PATH = "/ws/device"
CLOSE_REPLACED = 4000
CLOSE_UNAUTHORIZED = 4401
CLOSE_REVOKED = 4403

BACKOFF_CAP_SEC = 30.0
JITTER = 0.2  # a delay is shortened by up to 20 %, so it never exceeds the cap
STABLE_SEC = 10.0  # a connection this old (or that received a message) resets the backoff
RECV_POLL_SEC = 1.0  # how often the receive loop looks at ``stop``
OPEN_TIMEOUT_SEC = 5.0
CLOSE_TIMEOUT_SEC = 2.0
# The server pings every 20 s; the client pings too so that it notices a dead (half-open) link
# instead of waiting on it forever.
PING_INTERVAL_SEC = 30.0
PING_TIMEOUT_SEC = 20.0


def ws_url(server_url: str) -> str:
    """``https://h:p`` -> ``wss://h:p/ws/device``; ``http://`` -> ``ws://`` (``--dev`` only)."""
    parts = urlsplit(server_url)
    scheme = {"https": "wss", "http": "ws"}.get(parts.scheme.lower())
    if scheme is None:
        raise ValueError(f"unsupported server URL scheme {parts.scheme!r}")
    return urlunsplit((scheme, parts.netloc, parts.path.rstrip("/") + WS_PATH, "", ""))


def backoff_delay(attempt: int, rand: Callable[[], float] = random.random) -> float:
    """1, 2, 4, 8, 16, 30, 30 ... seconds, each shortened by a random jitter of up to 20 %."""
    base = min(BACKOFF_CAP_SEC, float(2 ** min(attempt, 16)))
    return base * (1.0 - JITTER * rand())


def _parse_command(msg: dict) -> PendingCommand | None:
    cid, ctype, payload = msg.get("id"), msg.get("command"), msg.get("payload")
    if type(cid) is not int or not isinstance(ctype, str):
        return None
    return PendingCommand(cid, ctype, payload if isinstance(payload, dict) else {})


class RealtimeClient:
    """Keeps one WebSocket to the server open, reconnecting with backoff, until ``stop``.

    ``ssl_context`` must be the pinned context for an https server (``PinMissing`` otherwise:
    there is never a fallback to the system trust store); None for http:// (``--dev``).
    """

    def __init__(
        self,
        api,
        store: Store,
        tclock: TrustedClock,
        wake: threading.Event,
        *,
        ssl_context: ssl.SSLContext | None,
        stop: threading.Event,
        sleep: Callable[[float], object] | None = None,
        rand: Callable[[], float] = random.random,
    ):
        dev = store.get_device()
        if dev is None:
            raise Unenrolled("no device")
        self._url = ws_url(dev.server_url)
        self._secure = self._url.startswith("wss://")
        if self._secure and ssl_context is None:
            raise PinMissing()
        self._api = api
        self._store = store
        self._tclock = tclock
        self._wake = wake
        self._ssl = ssl_context if self._secure else None
        self._stop = stop
        self._sleep = sleep if sleep is not None else stop.wait
        self._rand = rand

    def run(self) -> None:
        try:
            self._loop()
        finally:
            self._store.close()  # this thread's DB connection

    # -- reconnect loop -------------------------------------------------------------------------

    def _loop(self) -> None:
        dev = self._store.get_device()
        if dev is None or dev.state in ("revoked", "unenrolled"):
            log.info("realtime: device %s; not connecting", "missing" if dev is None else dev.state)
            return
        attempt = 0
        refresh_retry_used = False  # one immediate retry after 4401, until a stable connection
        while not self._stop.is_set():
            code, stable = None, False
            token = self._token()
            if token is _GONE:
                return
            if token is not None:
                code, stable = self._session(token)
            if self._stop.is_set():
                return
            if stable:
                attempt, refresh_retry_used = 0, False
            if code == CLOSE_REVOKED:
                log.warning("realtime: server closed the channel: device revoked")
                self._store.set_device_state("revoked")
                return
            if code == CLOSE_UNAUTHORIZED and token is not None and not refresh_retry_used:
                refresh_retry_used = True
                fresh = self._token(rejected=token)
                if fresh is _GONE:
                    return
                if fresh is not None:
                    attempt += 1  # counts as an attempt, but reconnects at once
                    continue
            if code == CLOSE_REPLACED:
                log.info("realtime: replaced by a newer connection of this device")
            delay = backoff_delay(attempt, self._rand)
            attempt += 1
            self._sleep(delay)

    def _token(self, rejected: str | None = None):
        """Access token, None on a transient failure, ``_GONE`` if the device is revoked/unenrolled."""
        try:
            return self._api.ensure_fresh_token(rejected=rejected)
        except DeviceRevoked:
            log.warning("realtime: device revoked")
            self._store.set_device_state("revoked")
        except Unenrolled:
            log.warning("realtime: device no longer enrolled")
            self._store.set_device_state("unenrolled")
        except (NetworkError, ApiError) as e:
            log.warning("realtime: token refresh failed: %s", e)
            return None
        except Exception:  # noqa: BLE001
            log.warning("realtime: token refresh failed", exc_info=True)
            return None
        return _GONE

    # -- one connection -------------------------------------------------------------------------

    def _session(self, token: str) -> tuple[int | None, bool]:
        """Connect, then receive until closed or stopped. Returns (close code, stable)."""
        try:
            ws = connect(
                self._url,
                ssl=self._ssl,
                additional_headers={"Authorization": f"Bearer {token}"},
                user_agent_header="ogk-agent",
                proxy=None,  # like the HTTP client (trust_env=False): no proxy from the environment
                open_timeout=OPEN_TIMEOUT_SEC,
                close_timeout=CLOSE_TIMEOUT_SEC,
                ping_interval=PING_INTERVAL_SEC,
                ping_timeout=PING_TIMEOUT_SEC,
                logger=_WS_LOG,
            )
        except Exception as e:  # noqa: BLE001
            if _is_cert_failure(e):
                log.error(CERT_MISMATCH_MSG)  # offline; never retried without the pin
            else:
                log.warning("realtime: connect failed: %s: %s", type(e).__name__, e)
            return None, False
        opened = time.monotonic()
        received = False
        with ws:  # leaving the block closes the socket (normal closure on stop)
            try:
                while not self._stop.is_set():
                    try:
                        raw = ws.recv(timeout=RECV_POLL_SEC)
                    except TimeoutError:
                        continue
                    received = True
                    self._handle(ws, raw)
                return None, True
            except ConnectionClosed as e:
                code = e.rcvd.code if e.rcvd is not None else None
                log.info("realtime: connection closed (code %s)", code)
                return code, received or time.monotonic() - opened >= STABLE_SEC
            except Exception:  # noqa: BLE001
                log.warning("realtime: connection failed", exc_info=True)
                return None, received or time.monotonic() - opened >= STABLE_SEC

    def _handle(self, ws, raw: str | bytes) -> None:
        if not isinstance(raw, str):
            log.debug("realtime: ignored a binary message")
            return
        try:
            msg = json.loads(raw)
        except ValueError:
            log.warning("realtime: ignored a malformed message")
            return
        if not isinstance(msg, dict) or type(msg.get("v")) is not int or msg["v"] != PROTOCOL_VERSION:
            log.warning("realtime: ignored a message of an unknown format")
            return
        kind = msg.get("type")
        if kind == "command":
            cmd = _parse_command(msg)
            if cmd is None:
                log.warning("realtime: ignored a malformed command")
                return
            try:
                new = process_command(self._store, self._tclock, cmd)
            except Exception:  # noqa: BLE001 - logged there; no ack, so the server re-sends it
                return
            # Acked even if it was a duplicate: the server must stop re-sending it.
            ws.send(json.dumps({"v": PROTOCOL_VERSION, "type": "ack", "id": cmd.id}))
            if new:
                log.info("realtime: applied command id=%s type=%s", cmd.id, cmd.type)
                self._wake.set()  # let the sync loop upload the resulting events now
        elif kind == "policy_changed":
            self._wake.set()  # the sync thread fetches and verifies the new policy
        else:
            log.debug("realtime: ignored message type %r", kind)


_GONE = object()
