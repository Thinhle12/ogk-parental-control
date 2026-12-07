"""Overlapped read/write on a pipe handle, interruptible by stop events (Windows only).

Overlapped I/O lets one thread read while another writes on the same handle
(synchronous handles serialise all I/O), and lets a blocked read be abandoned
when a stop event fires.
"""

from __future__ import annotations

import pywintypes
import win32event
import win32file

READ_CHUNK = 4096


class OverlappedPipe:
    """Wraps an overlapped pipe handle. The caller serialises writes and closing."""

    def __init__(self, handle) -> None:
        self.handle = handle
        self._read_ov = pywintypes.OVERLAPPED()
        self._read_ov.hEvent = win32event.CreateEvent(None, True, False, None)
        self._write_ov = pywintypes.OVERLAPPED()
        self._write_ov.hEvent = win32event.CreateEvent(None, True, False, None)
        self._buf = win32file.AllocateReadBuffer(READ_CHUNK)

    def read(self, stop_events: list) -> bytes | None:
        """Next chunk of bytes; None if a stop event fired; ConnectionError if the pipe broke."""
        try:
            win32file.ReadFile(self.handle, self._buf, self._read_ov)
        except pywintypes.error as exc:
            raise ConnectionError(f"pipe read failed: {exc.strerror}") from None
        idx = win32event.WaitForMultipleObjects(
            [self._read_ov.hEvent, *stop_events], False, win32event.INFINITE
        )
        if idx != win32event.WAIT_OBJECT_0:
            self._cancel(self._read_ov)
            return None
        try:
            n = win32file.GetOverlappedResult(self.handle, self._read_ov, False)
        except pywintypes.error as exc:
            raise ConnectionError(f"pipe read failed: {exc.strerror}") from None
        return bytes(self._buf[:n])

    def write(self, data: bytes, timeout_ms: int) -> None:
        """Write all of ``data`` or raise ConnectionError (also on timeout)."""
        try:
            win32file.WriteFile(self.handle, data, self._write_ov)
        except pywintypes.error as exc:
            raise ConnectionError(f"pipe write failed: {exc.strerror}") from None
        rc = win32event.WaitForSingleObject(self._write_ov.hEvent, timeout_ms)
        if rc != win32event.WAIT_OBJECT_0:
            self._cancel(self._write_ov)
            raise ConnectionError("pipe write timed out")
        try:
            n = win32file.GetOverlappedResult(self.handle, self._write_ov, False)
        except pywintypes.error as exc:
            raise ConnectionError(f"pipe write failed: {exc.strerror}") from None
        if n != len(data):
            raise ConnectionError("short pipe write")

    def _cancel(self, ov) -> None:
        # CancelIo only cancels I/O issued by the calling thread, which is the
        # thread that started this operation. Wait for it to settle so the
        # kernel no longer touches the buffer/OVERLAPPED.
        try:
            win32file.CancelIo(self.handle)
            win32file.GetOverlappedResult(self.handle, ov, True)
        except pywintypes.error:
            pass  # ERROR_OPERATION_ABORTED (expected) or the pipe already broke

    def close(self) -> None:
        try:
            win32file.CloseHandle(self.handle)
        except pywintypes.error:
            pass
