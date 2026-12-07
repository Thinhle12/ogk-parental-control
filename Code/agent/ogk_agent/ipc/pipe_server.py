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
from pathlib import Path

import ntsecuritycon
import psutil
import pywintypes
import win32api
import win32event
import win32file
import win32pipe
import win32security
import winerror

from ogk_agent.ipc._winio import OverlappedPipe
from ogk_agent.ipc.protocol import (
    HELPER_TO_SERVICE,
    MAX_LINE_BYTES,
    PIPE_NAME,
    ProtocolError,
    decode,
    validate_report,
)

log = logging.getLogger(__name__)

_FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
_PIPE_REJECT_REMOTE_CLIENTS = 0x00000008
_BUFFER_SIZE = 65536
_WRITE_TIMEOUT_MS = 1000
_JOIN_TIMEOUT_SEC = 1.5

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


class _Connection:
    def __init__(self, handle) -> None:
        self.pipe = OverlappedPipe(handle)
        self.stop_event = win32event.CreateEvent(None, True, False, None)
        self.closed = False

    def request_drop(self) -> None:
        win32event.SetEvent(self.stop_event)


class PipeServer:
    def __init__(self, allowed_client_exe: Path | None, name: str = PIPE_NAME) -> None:
        self._name = name
        self._allowed = _norm_path(allowed_client_exe) if allowed_client_exe is not None else None
        self._sa = _security_attributes()
        self._stop_event = win32event.CreateEvent(None, True, False, None)
        self._send_lock = threading.Lock()
        self._state_lock = threading.Lock()
        self._conn: _Connection | None = None
        self._threads: list[threading.Thread] = []
        self._accept_thread: threading.Thread | None = None
        self._report: tuple[int, str | None, float] | None = None
        self._hello_at: float | None = None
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

    def _accept_loop(self, handle) -> None:
        while True:
            if handle is None:
                if self._stopped():
                    return
                try:
                    handle = self._create_instance(first=False)
                except pywintypes.error:
                    log.exception("CreateNamedPipe failed")
                    if win32event.WaitForSingleObject(self._stop_event, 1000) == 0:
                        return
                    continue
            result = self._wait_connect(handle)
            if result is not True:
                win32file.CloseHandle(handle)
                if result is False or win32event.WaitForSingleObject(self._stop_event, 100) == 0:
                    return
                handle = None
                continue
            if self._client_allowed(handle):
                self._adopt(handle)
            else:
                self._reject(handle)
            handle = None

    def _wait_connect(self, handle) -> bool | None:
        """Wait for a client: True connected, False stopped, None failed (retry)."""
        ov = pywintypes.OVERLAPPED()
        ov.hEvent = win32event.CreateEvent(None, True, False, None)
        try:
            rc = win32pipe.ConnectNamedPipe(handle, ov)
        except pywintypes.error as exc:
            if exc.winerror == winerror.ERROR_PIPE_CONNECTED:
                return True
            log.warning("ConnectNamedPipe failed: %s", exc.strerror)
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
        return True

    def _reject(self, handle) -> None:
        try:
            win32pipe.DisconnectNamedPipe(handle)
        except pywintypes.error:
            pass
        win32file.CloseHandle(handle)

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
                with self._state_lock:
                    self._hello_at = now
            elif kind == "ack" and msg.get("what") == "lock_shown":
                with self._state_lock:
                    self._lock_ack_at = now
        except ProtocolError as exc:
            log.warning("invalid pipe message ignored: %s", exc)
