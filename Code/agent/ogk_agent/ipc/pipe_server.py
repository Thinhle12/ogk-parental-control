"""Service end of the helper pipe (spec 5.4). Windows only.

One active client (the session helper) at a time: a newly connected client
replaces the previous one. Accepting and reading use overlapped I/O waiting on
a stop event, so ``stop()`` returns promptly.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

import ntsecuritycon
import psutil
import pywintypes
import win32api
import win32event
import win32file
import win32pipe
import win32security
import win32ts
import winerror

from ogk_agent.ipc._winio import OverlappedPipe
from ogk_agent.ipc.protocol import (
    HELPER_TO_SERVICE,
    MAX_LINE_BYTES,
    PIPE_NAME,
    ProtocolError,
    decode,
    validate_child_request,
    validate_report,
)

log = logging.getLogger(__name__)

_FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
_PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
_BUFFER_SIZE = 65536
_WRITE_TIMEOUT_MS = 1000
_JOIN_TIMEOUT_SEC = 1.5
_CREATE_ERROR_LOG_INTERVAL_SEC = 60.0

_SID_SYSTEM = "S-1-5-18"
_SID_ADMINISTRATORS = "S-1-5-32-544"
_SID_INTERACTIVE = "S-1-5-4"
# Not GENERIC_WRITE: for pipes that includes FILE_CREATE_PIPE_INSTANCE, which
# would let the child create a fake server instance of our pipe.
_INTERACTIVE_ACCESS = (
    ntsecuritycon.FILE_READ_DATA
    | ntsecuritycon.FILE_WRITE_DATA
    | ntsecuritycon.FILE_READ_ATTRIBUTES
    | ntsecuritycon.SYNCHRONIZE
)


def _security_attributes() -> win32security.SECURITY_ATTRIBUTES:
    """DACL: SYSTEM, Administrators (and the creating account) full control;
    INTERACTIVE data read/write only."""
    acl = win32security.ACL()
    entries = [
        (_SID_SYSTEM, ntsecuritycon.GENERIC_ALL),
        (_SID_ADMINISTRATORS, ntsecuritycon.GENERIC_ALL),
        (_SID_INTERACTIVE, _INTERACTIVE_ACCESS),
    ]
    # The creating account needs FILE_CREATE_PIPE_INSTANCE to add instances.
    # In production that is SYSTEM (already listed); in tests / --dev it is
    # the (possibly non-elevated) developer account.
    own = _current_user_sid()
    if own not in {sid for sid, _ in entries}:
        entries.append((own, ntsecuritycon.GENERIC_ALL))
    for sid, mask in entries:
        acl.AddAccessAllowedAce(
            win32security.ACL_REVISION, mask, win32security.ConvertStringSidToSid(sid)
        )
    sd = win32security.SECURITY_DESCRIPTOR()
    sd.SetSecurityDescriptorDacl(1, acl, 0)
    sa = win32security.SECURITY_ATTRIBUTES()
    sa.SECURITY_DESCRIPTOR = sd
    sa.bInheritHandle = 0
    return sa


def _current_user_sid() -> str:
    token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(), win32security.TOKEN_QUERY
    )
    try:
        sid, _ = win32security.GetTokenInformation(token, win32security.TokenUser)
    finally:
        token.Close()
    return win32security.ConvertSidToStringSid(sid)


def _norm_path(path: str | os.PathLike) -> str:
    return os.path.normcase(os.path.realpath(path))


def session_matches(client_session: int | None, expected: int | None) -> bool:
    """The client must run in the child's console session when that is known."""
    return expected is None or client_session == expected


class _Connection:
    def __init__(self, handle) -> None:
        self.pipe = OverlappedPipe(handle)
        self.stop_event = win32event.CreateEvent(None, True, False, None)
        self.closed = False

    def request_drop(self) -> None:
        win32event.SetEvent(self.stop_event)


class PipeServer:
    def __init__(
        self,
        allowed_client_exe: Path | None,
        name: str = PIPE_NAME,
        expected_session: Callable[[], int | None] | None = None,
        on_view_today: Callable[[], None] | None = None,
        on_child_request: Callable[[str, int | None, str], None] | None = None,
    ) -> None:
        self._name = name
        self._on_view_today = on_view_today
        self._on_child_request = on_child_request
        # Current child console session id (None = unknown: no session check).
        self._expected_session = expected_session
        self._allowed = _norm_path(allowed_client_exe) if allowed_client_exe is not None else None
        self._sa = _security_attributes()
        self._stop_event = win32event.CreateEvent(None, True, False, None)
        self._send_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._conn: _Connection | None = None
        self._threads: list[threading.Thread] = []
        self._accept_thread: threading.Thread | None = None
        self._spare = None
        self._last_create_error_log: float | None = None
        self._report: tuple[int, str | None, float] | None = None
        self._hello_at: float | None = None
        self._hello_sid: int | None = None
        self._lock_ack_at: float | None = None

    # ---- recorded state -------------------------------------------------

    def latest_report(self) -> tuple[int, str | None, float] | None:
        with self._state_lock:
            return self._report

    @property
    def hello_received_at(self) -> float | None:
        with self._state_lock:
            return self._hello_at

    @property
    def hello_session_id(self) -> int | None:
        """Session id the helper reported in its last hello."""
        with self._state_lock:
            return self._hello_sid

    @property
    def lock_ack_at(self) -> float | None:
        with self._state_lock:
            return self._lock_ack_at

    # ---- lifecycle ------------------------------------------------------

    def start(self) -> None:
        if self._accept_thread is not None:
            raise RuntimeError("PipeServer already started")
        win32event.ResetEvent(self._stop_event)
        # Create the first instance here so a squatted name fails loudly.
        first = self._create_instance(first=True)
        self._accept_thread = threading.Thread(
            target=self._accept_loop, args=(first,), name="ogk-pipe-accept", daemon=True
        )
        self._accept_thread.start()

    def stop(self) -> None:
        win32event.SetEvent(self._stop_event)
        if self._accept_thread is not None:
            self._accept_thread.join(_JOIN_TIMEOUT_SEC)
            self._accept_thread = None
        for t in list(self._threads):
            t.join(_JOIN_TIMEOUT_SEC)
        self._threads = [t for t in self._threads if t.is_alive()]

    def has_client(self) -> bool:
        with self._send_lock:
            return self._conn is not None

    def send(self, msg: bytes) -> None:
        """Send to the connected client; silently dropped if none or the write fails."""
        with self._send_lock:
            conn = self._conn
            if conn is None or conn.closed:
                return
            try:
                conn.pipe.write(msg, _WRITE_TIMEOUT_MS)
            except ConnectionError as exc:
                log.info("pipe client gone on send: %s", exc)
                self._conn = None
                conn.request_drop()

    # ---- internals ------------------------------------------------------

    def _create_instance(self, first: bool):
        open_mode = win32pipe.PIPE_ACCESS_DUPLEX | win32file.FILE_FLAG_OVERLAPPED
        if first:
            open_mode |= _FILE_FLAG_FIRST_PIPE_INSTANCE
        return win32pipe.CreateNamedPipe(
            self._name,
            open_mode,
            win32pipe.PIPE_TYPE_BYTE
            | win32pipe.PIPE_READMODE_BYTE
            | win32pipe.PIPE_WAIT
            | _PIPE_REJECT_REMOTE_CLIENTS,
            win32pipe.PIPE_UNLIMITED_INSTANCES,
            _BUFFER_SIZE,
            _BUFFER_SIZE,
            0,
            self._sa,
        )

    def _stopped(self) -> bool:
        return win32event.WaitForSingleObject(self._stop_event, 0) == win32event.WAIT_OBJECT_0

    def _accept_loop(self, listening) -> None:
        """Serve connections while always holding one listening instance.

        The listening handle is never closed before stop(): a rejected or failed
        connection is disconnected and the same handle listens again, and an
        accepted client is handed over only after a replacement instance
        exists. So the pipe name never disappears and cannot be squatted.
        """
        try:
            while not self._stopped():
                try:
                    if not self._serve_one(listening):
                        return
                except Exception:
                    log.exception("pipe accept loop error")
                    self._disconnect(listening)
                    if self._wait_stop(1.0):
                        return
                    continue
                if self._spare is not None:
                    listening, self._spare = self._spare, None
        finally:
            win32file.CloseHandle(listening)

    def _serve_one(self, listening) -> bool:
        """Handle one connection on ``listening``; False when stopped.

        Sets ``self._spare`` to the instance that should listen next when
        ``listening`` was handed to a client.
        """
        result = self._wait_connect(listening)
        if result is False:
            return False
        if result is None:  # client vanished before/while connecting
            self._disconnect(listening)
            return not self._wait_stop(0.05)
        if not self._client_allowed(listening):
            self._disconnect(listening)
            return True
        try:
            spare = self._create_instance(first=False)
        except pywintypes.error as exc:
            self._log_create_failure(exc)
            self._disconnect(listening)  # keep listening on the same handle
            return not self._wait_stop(1.0)
        self._adopt(listening)
        self._spare = spare
        return True

    def _wait_stop(self, seconds: float) -> bool:
        """Sleep up to ``seconds``; True if stop was requested."""
        rc = win32event.WaitForSingleObject(self._stop_event, int(seconds * 1000))
        return rc == win32event.WAIT_OBJECT_0

    def _log_create_failure(self, exc: pywintypes.error) -> None:
        now = time.monotonic()
        if self._last_create_error_log is not None and (
            now - self._last_create_error_log < _CREATE_ERROR_LOG_INTERVAL_SEC
        ):
            return
        self._last_create_error_log = now
        if exc.winerror == winerror.ERROR_ACCESS_DENIED:
            log.error("CreateNamedPipe access denied: possible pipe squatting on %s", self._name)
        else:
            log.error("CreateNamedPipe failed: %s", exc.strerror)

    def _wait_connect(self, handle) -> bool | None:
        """Wait for a client: True connected, False stopped, None failed (retry)."""
        ov = pywintypes.OVERLAPPED()
        ov.hEvent = win32event.CreateEvent(None, True, False, None)
        try:
            rc = win32pipe.ConnectNamedPipe(handle, ov)
        except pywintypes.error as exc:
            if exc.winerror == winerror.ERROR_PIPE_CONNECTED:
                return True
            # ERROR_NO_DATA: the client already closed; routine, don't flood the log.
            level = logging.DEBUG if exc.winerror == winerror.ERROR_NO_DATA else logging.WARNING
            log.log(level, "ConnectNamedPipe failed: %s", exc.strerror)
            return None
        if rc == winerror.ERROR_PIPE_CONNECTED:
            return True
        idx = win32event.WaitForMultipleObjects(
            [ov.hEvent, self._stop_event], False, win32event.INFINITE
        )
        if idx == win32event.WAIT_OBJECT_0:
            try:
                win32file.GetOverlappedResult(handle, ov, False)
                return True
            except pywintypes.error as exc:
                log.warning("pipe connect failed: %s", exc.strerror)
                return None
        try:
            win32file.CancelIo(handle)
            win32file.GetOverlappedResult(handle, ov, True)
        except pywintypes.error:
            pass
        return False

    def _client_allowed(self, handle) -> bool:
        if self._allowed is None:
            return True
        pid = None
        exe = None
        try:
            pid = win32pipe.GetNamedPipeClientProcessId(handle)
            exe = psutil.Process(pid).exe()
        except (pywintypes.error, psutil.Error, OSError):
            log.warning("pipe client rejected: cannot identify (pid=%s)", pid)
            return False
        if _norm_path(exe) != self._allowed:
            log.warning("pipe client rejected: pid=%s exe=%s", pid, exe)
            return False
        if self._expected_session is not None:
            expected = self._expected_session()
            client_session = None
            if expected is not None:
                try:
                    client_session = win32ts.ProcessIdToSessionId(pid)
                except pywintypes.error:
                    pass
            if not session_matches(client_session, expected):
                log.warning("pipe client rejected: pid=%s session=%s, child session=%s",
                            pid, client_session, expected)
                return False
        return True

    @staticmethod
    def _disconnect(handle) -> None:
        try:
            win32pipe.DisconnectNamedPipe(handle)
        except pywintypes.error:
            pass

    def _adopt(self, handle) -> None:
        conn = _Connection(handle)
        with self._send_lock:
            old = self._conn
            self._conn = conn
        if old is not None:
            old.request_drop()
        self._threads = [t for t in self._threads if t.is_alive()]
        t = threading.Thread(
            target=self._read_loop, args=(conn,), name="ogk-pipe-client", daemon=True
        )
        self._threads.append(t)
        t.start()

    def _read_loop(self, conn: _Connection) -> None:
        buf = b""
        discarding = False
        try:
            while True:
                data = conn.pipe.read([conn.stop_event, self._stop_event])
                if data is None:
                    return
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if discarding:
                        discarding = False
                        continue
                    self._handle_line(line)
                if len(buf) > MAX_LINE_BYTES:
                    if not discarding:
                        log.warning("pipe line exceeds %d bytes; discarded", MAX_LINE_BYTES)
                    buf = b""
                    discarding = True
        except ConnectionError:
            return
        finally:
            with self._send_lock:
                if self._conn is conn:
                    self._conn = None
                conn.closed = True
                try:
                    win32pipe.DisconnectNamedPipe(conn.pipe.handle)
                except pywintypes.error:
                    pass
                conn.pipe.close()

    def _handle_line(self, line: bytes) -> None:
        try:
            msg = decode(line, HELPER_TO_SERVICE)
            now = time.monotonic()
            kind = msg["type"]
            if kind == "report":
                idle, fg = validate_report(msg)
                with self._state_lock:
                    self._report = (idle, fg, now)
            elif kind == "hello":
                sid = msg.get("session_id")
                with self._state_lock:
                    self._hello_at = now
                    self._hello_sid = sid if isinstance(sid, int) and not isinstance(sid, bool) else None
            elif kind == "view_today":
                if self._on_view_today is not None:
                    self._on_view_today()  # must return quickly: the provider works on its own thread
            elif kind == "child_request":
                request = validate_child_request(msg)
                if self._on_child_request is not None:
                    self._on_child_request(*request)  # must return quickly, like view_today
            elif kind == "ack" and msg.get("what") == "lock_shown":
                with self._state_lock:
                    self._lock_ack_at = now
        except ProtocolError as exc:
            log.warning("invalid pipe message ignored: %s", exc)
