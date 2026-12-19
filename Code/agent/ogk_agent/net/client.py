"""HTTP client for the OGK server (Bearer auth, single refresh-and-retry)."""
from __future__ import annotations

import logging
import ssl
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

import httpx

from ogk_agent.net.pinning import pinned_context, require_pin
from ogk_agent.store.repo import Store

log = logging.getLogger(__name__)

CERT_MISMATCH_MSG = "server certificate does not match the pinned certificate"
# ensure_fresh_token refreshes an access token that expires within this margin
REFRESH_MARGIN = timedelta(seconds=60)


class NetworkError(Exception):
    pass


class DeviceRevoked(Exception):
    pass


class Unenrolled(Exception):
    pass


class BatchRejected(Exception):
    pass


class ApiError(Exception):
    def __init__(self, status: int, error_code: str):
        super().__init__(f"{status} {error_code}")
        self.status = status
        self.error_code = error_code


@dataclass
class ClaimResult:
    device_id: int
    child_id: int
    access_token: str
    refresh_token: str
    access_expires_at: datetime
    server_public_key: str


@dataclass
class PolicyEnvelope:
    policy_id: int
    version: int
    rules_json: str
    signature: str
    server_public_key: str


@dataclass
class PendingCommand:
    id: int
    type: str
    payload: dict


@dataclass
class HeartbeatResult:
    policy_changed: bool
    commands: list[PendingCommand]


def make_http(server_url: str, ca_path: str | None) -> httpx.Client:
    """``ca_path`` is the pinned server certificate (or, with ``--dev``, a plain CA file).

    Raises ``PinMissing`` for https:// without one: never falls back to system trust.
    """
    pem = require_pin(server_url, ca_path)
    if pem is None:  # http:// (dev): no TLS at all
        return httpx.Client(base_url=server_url, timeout=10)
    # trust_env=False: SSL_CERT_FILE / SSL_CERT_DIR / proxy variables cannot widen trust.
    return httpx.Client(base_url=server_url, verify=pinned_context(pem), timeout=10,
                        trust_env=False)


def _is_cert_failure(e: BaseException) -> bool:
    seen: set[int] = set()
    cur: BaseException | None = e
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, ssl.SSLCertVerificationError) or "CERTIFICATE_VERIFY_FAILED" in str(cur):
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _network_error(e: httpx.RequestError) -> NetworkError:
    """Map a transport error; a TLS verify failure is logged (never retried without the pin)."""
    if _is_cert_failure(e):
        log.error(CERT_MISMATCH_MSG)
        return NetworkError(CERT_MISMATCH_MSG)
    return NetworkError(str(e))


def _utc(s: str) -> datetime:
    dt = datetime.fromisoformat(s)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _error_code(r: httpx.Response) -> str:
    try:
        return str(r.json().get("error_code", ""))
    except (ValueError, AttributeError):
        return ""


def claim(
    http: httpx.Client,
    code: str,
    fingerprint: str,
    device_name: str,
    child_name: str | None = None,
    birth_year: int | None = None,
) -> ClaimResult:
    body: dict = {"code": code, "fingerprint": fingerprint, "device_name": device_name}
    if child_name is not None:
        body["child_name"] = child_name
    if birth_year is not None:
        body["birth_year"] = birth_year
    try:
        r = http.post("/enroll/claim", json=body)
    except httpx.RequestError as e:
        raise _network_error(e) from e
    if r.status_code >= 500:
        raise NetworkError(f"server error {r.status_code}")
    if r.status_code != 201:
        raise ApiError(r.status_code, _error_code(r))
    try:
        d = r.json()
        return ClaimResult(
            d["device_id"], d["child_id"], d["access_token"], d["refresh_token"],
            _utc(d["access_expires_at"]), d["server_public_key"],
        )
    except (ValueError, KeyError, TypeError) as e:
        raise NetworkError("malformed claim response") from e


class ApiClient:
    def __init__(self, http: httpx.Client, store: Store):
        self._http = http
        self._store = store
        self.last_server_time: datetime | None = None
        # The sync and realtime threads share this client. The server rotates the refresh token,
        # so two concurrent refreshes would make the second one fail (-> Unenrolled).
        self._refresh_lock = threading.Lock()

    def _send(self, method: str, path: str, json: dict | None, access: str) -> httpx.Response:
        try:
            return self._http.request(
                method, path, json=json, headers={"Authorization": f"Bearer {access}"}
            )
        except httpx.RequestError as e:
            raise _network_error(e) from e

    def _refresh(self, stale_access: str) -> None:
        """Refresh the tokens, unless another thread already replaced ``stale_access``."""
        with self._refresh_lock:
            dev = self._store.get_device()
            if dev is None or not dev.refresh_token:  # none, or token undecryptable
                raise Unenrolled("no device")
            if dev.access_token != stale_access:
                return
            self._refresh_locked(dev)

    def _refresh_locked(self, dev) -> None:
        try:
            r = self._http.post("/enroll/refresh", json={"refresh_token": dev.refresh_token})
        except httpx.RequestError as e:
            raise _network_error(e) from e
        if r.status_code == 401:
            if _error_code(r) == "DEVICE_REVOKED":
                raise DeviceRevoked()
            raise Unenrolled("refresh rejected")
        if r.status_code >= 500:
            raise NetworkError(f"server error {r.status_code}")
        if r.status_code != 200:
            raise ApiError(r.status_code, _error_code(r))
        try:
            d = r.json()
            self._store.update_tokens(d["access_token"], d["refresh_token"], _utc(d["access_expires_at"]))
        except (ValueError, KeyError, TypeError) as e:
            raise NetworkError("malformed refresh response") from e

    def _call(self, method: str, path: str, json: dict | None = None, ok_404: bool = False):
        dev = self._store.get_device()
        if dev is None or not dev.access_token:  # none, or token undecryptable
            raise Unenrolled("no device")
        r = self._send(method, path, json, dev.access_token)
        if r.status_code == 401 and _error_code(r) == "TOKEN_EXPIRED":
            self._refresh(dev.access_token)
            r = self._send(method, path, json, self._store.get_device().access_token)
        if r.status_code == 401 and _error_code(r) == "DEVICE_REVOKED":
            raise DeviceRevoked()
        if r.status_code >= 500:
            raise NetworkError(f"server error {r.status_code}")
        if 200 <= r.status_code < 300:
            date = r.headers.get("Date")
            if date:
                try:
                    t = parsedate_to_datetime(date)
                    self.last_server_time = (
                        t.replace(tzinfo=timezone.utc) if t.tzinfo is None else t.astimezone(timezone.utc)
                    )
                except (TypeError, ValueError):
                    pass
            return r
        if ok_404 and r.status_code == 404:
            return None
        if path == "/events" and r.status_code == 422:
            raise BatchRejected()
        raise ApiError(r.status_code, _error_code(r))

    def ensure_fresh_token(self, rejected: str | None = None) -> str:
        """The access token to present (e.g. on the WebSocket), refreshed first when needed.

        Refreshes when the stored token expires within ``REFRESH_MARGIN`` or is ``rejected``
        (the server refused it). Raises ``DeviceRevoked`` / ``Unenrolled`` / ``NetworkError``
        like any other call.
        """
        dev = self._store.get_device()
        if dev is None or not dev.access_token:  # none, or token undecryptable
            raise Unenrolled("no device")
        expiring = dev.access_expires_at - REFRESH_MARGIN <= datetime.now(timezone.utc)
        if expiring or (rejected is not None and rejected == dev.access_token):
            self._refresh(dev.access_token)
            dev = self._store.get_device()
        return dev.access_token

    def get_json(self, path: str) -> dict:
        """GET a JSON document with the device token (the child's own report and audit)."""
        r = self._call("GET", path)
        try:
            d = r.json()
        except ValueError as e:
            raise NetworkError("malformed response") from e
        if not isinstance(d, dict):
            raise NetworkError("malformed response")
        return d

    def get_policy(self) -> PolicyEnvelope | None:
        r = self._call("GET", "/policy/current", ok_404=True)
        if r is None:
            return None
        try:
            d = r.json()
            return PolicyEnvelope(
                d["policy_id"], d["version"], d["rules_json"], d["signature"], d["server_public_key"]
            )
        except (ValueError, KeyError, TypeError) as e:
            raise NetworkError("malformed policy response") from e

    def heartbeat(self, policy_version: int | None, used_sec: int, status: str) -> HeartbeatResult:
        r = self._call(
            "POST", "/heartbeat",
            {"policy_version": policy_version, "quota_used_today_sec": used_sec, "status": status},
        )
        try:
            d = r.json()
            cmds = [PendingCommand(c["id"], c["type"], c.get("payload") or {}) for c in d["pending_commands"]]
            return HeartbeatResult(bool(d["policy_changed"]), cmds)
        except (ValueError, KeyError, TypeError) as e:
            raise NetworkError("malformed heartbeat response") from e

    def post_events(self, events: list[dict]) -> int:
        r = self._call("POST", "/events", {"events": events})
        try:
            return int(r.json()["accepted"])
        except (ValueError, KeyError, TypeError) as e:
            raise NetworkError("malformed events response") from e

    def create_request(self, type_: str, message: str) -> None:
        """The child asks the parent for something (``extend_time`` / ``unblock_mistake``)."""
        self._call("POST", "/requests", {"type": type_, "message": message})

    def list_requests(self, child_id: int) -> list[dict]:
        """The child's own requests, newest first (the device token may read its child's data)."""
        r = self._call("GET", f"/requests?child_id={int(child_id)}")
        try:
            d = r.json()
        except ValueError as e:
            raise NetworkError("malformed response") from e
        if not isinstance(d, list):
            raise NetworkError("malformed response")
        return d

    def ack(self, command_id: int) -> None:
        self._call("POST", f"/commands/{command_id}/ack")
