"""Helper end of the service pipe (spec 5.4). Windows only."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Iterator

import ntsecuritycon
import pywintypes
import win32event
import win32file
import win32pipe
import winerror

from ogk_agent.ipc._winio import OverlappedPipe
from ogk_agent.ipc.protocol import (
    MAX_LINE_BYTES,
    PIPE_NAME,
    SERVICE_TO_HELPER,
    ProtocolError,
    decode,
)

log = logging.getLogger(__name__)

# Don't let the pipe server impersonate the helper beyond identification.
_SECURITY_SQOS_PRESENT = 0x00100000
_SECURITY_IDENTIFICATION = 0x00010000
_WRITE_TIMEOUT_MS = 2000
# Exactly what the pipe's DACL grants INTERACTIVE; GENERIC_READ|GENERIC_WRITE
# would also ask for READ_CONTROL/FILE_WRITE_ATTRIBUTES etc. and be denied.
_CLIENT_ACCESS = (
    ntsecuritycon.FILE_READ_DATA
    | ntsecuritycon.FILE_WRITE_DATA
    | ntsecuritycon.FILE_READ_ATTRIBUTES
    | ntsecuritycon.SYNCHRONIZE
)


def server_session_ok(server_session_id: int | None, verify: bool) -> bool:
    """The real service runs in session 0; anything else may be a fake server."""
    if not verify:
        return True
    return server_session_id == 0


def _server_session_id(handle) -> int | None:
    try:
        # Asked of the pipe handle itself: a standard-user helper cannot open the SYSTEM
        # service process, so ProcessIdToSessionId(server pid) is denied.
        return win32pipe.GetNamedPipeServerSessionId(handle)
    except pywintypes.error:
        return None


class PipeClient:
    def __init__(self, name: str = PIPE_NAME, verify_server: bool = True) -> None:
        """``verify_server=False`` skips the session-0 server check (tests / --dev)."""
        self._name = name
        self._verify_server = verify_server
        self._pipe: OverlappedPipe | None = None
        self._lock = threading.Lock()  # guards writes, _closed, _reading, closing
        self._closed = False
        self._reading = False
        self._stop_event = win32event.CreateEvent(None, True, False, None)

    def connect(self, timeout_sec: float = 5) -> None:
        """Open the pipe, retrying until ``timeout_sec``; TimeoutError if it never opens.

        ConnectionRefusedError if the server process is not in session 0 (unless
        ``verify_server`` is False).
        """
        if self._pipe is not None:
            raise RuntimeError("already connected")
        deadline = time.monotonic() + timeout_sec
        while True:
            try:
                handle = win32file.CreateFile(
                    self._name,
                    _CLIENT_ACCESS,
                    0,
                    None,
                    win32file.OPEN_EXISTING,
                    win32file.FILE_FLAG_OVERLAPPED
                    | _SECURITY_SQOS_PRESENT
                    | _SECURITY_IDENTIFICATION,
                    None,
                )
                break
            except pywintypes.error as exc:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError(f"pipe {self._name} not available") from None
                if exc.winerror == winerror.ERROR_PIPE_BUSY:
                    try:
                        win32pipe.WaitNamedPipe(self._name, max(1, int(min(remaining, 1) * 1000)))
                    except pywintypes.error:
                        pass
                elif exc.winerror == winerror.ERROR_FILE_NOT_FOUND:
                    time.sleep(min(0.05, remaining))
                else:
                    raise ConnectionError(f"cannot open pipe: {exc.strerror}") from None
        session = _server_session_id(handle) if self._verify_server else None
        if not server_session_ok(session, self._verify_server):
            win32file.CloseHandle(handle)
            log.warning("pipe server refused: not in session 0 (session=%s)", session)
            raise ConnectionRefusedError("pipe server is not the system service")
        self._pipe = OverlappedPipe(handle)

    def send(self, msg: bytes) -> None:
        """Write one encoded message; ConnectionError if not connected or the pipe broke."""
        with self._lock:
            if self._pipe is None or self._closed:
                raise ConnectionError("pipe not connected")
            self._pipe.write(msg, _WRITE_TIMEOUT_MS)

    def messages(self) -> Iterator[dict]:
        """Yield decoded service messages until the pipe closes or ``close()`` is called."""
        with self._lock:
            if self._pipe is None or self._closed or self._reading:
                return
            self._reading = True
            pipe = self._pipe
        buf = b""
        discarding = False
        try:
            while True:
                try:
                    data = pipe.read([self._stop_event])
                except ConnectionError:
                    return
                if data is None:
                    return
                buf += data
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    if discarding:
                        discarding = False
                        continue
                    try:
                        msg = decode(line, SERVICE_TO_HELPER)
                    except ProtocolError as exc:
                        log.warning("invalid pipe message ignored: %s", exc)
                        continue
                    yield msg
                if len(buf) > MAX_LINE_BYTES:
                    if not discarding:
                        log.warning("pipe line exceeds %d bytes; discarded", MAX_LINE_BYTES)
                    buf = b""
                    discarding = True
        finally:
            with self._lock:
                self._reading = False
                if self._closed:
                    pipe.close()

    def close(self) -> None:
        """Close the pipe; a running ``messages()`` loop ends promptly."""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            win32event.SetEvent(self._stop_event)
            # The reader closes the handle itself once its pending read settles.
            if self._pipe is not None and not self._reading:
                self._pipe.close()
