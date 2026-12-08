"""Process listing, executable hashing and killing for app control (spec 4.2-4.3).

Only exe file names, paths and hashes are read (NT2): never window titles or command lines.
"""
from __future__ import annotations

import hashlib
import logging
import os
import threading
from typing import Protocol

import psutil

from ogk_agent.core.appblock import ProcInfo

log = logging.getLogger(__name__)

MAX_HASH_BYTES = 256 * 1024 * 1024
_BLOCK = 1024 * 1024


class HashCache:
    """SHA-256 of executables, cached in memory by (path, size, mtime_ns)."""

    def __init__(self, max_bytes: int = MAX_HASH_BYTES) -> None:
        self._max = max_bytes
        self._cache: dict[str, tuple[tuple[int, int], str]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def _stamp(path: str) -> tuple[int, int] | None:
        try:
            st = os.stat(path)
        except OSError:
            return None
        return (st.st_size, st.st_mtime_ns)

    def get(self, path: str) -> str | None:
        stamp = self._stamp(path) if path else None
        if stamp is None:
            return None
        with self._lock:
            hit = self._cache.get(path)
        return hit[1] if hit is not None and hit[0] == stamp else None

    def compute(self, path: str) -> str | None:
        stamp = self._stamp(path) if path else None
        if stamp is None or stamp[0] > self._max:
            return None
        cached = self.get(path)
        if cached is not None:
            return cached
        h = hashlib.sha256()
        try:
            with open(path, "rb") as f:
                while block := f.read(_BLOCK):
                    h.update(block)
        except OSError:
            return None
        digest = h.hexdigest()
        if self._stamp(path) != stamp:  # changed while reading: do not cache a torn value
            return None
        with self._lock:
            self._cache[path] = (stamp, digest)
        return digest


class ProcessSource(Protocol):
    def list(self) -> list[ProcInfo]:
        """The managed child's processes; ``sha256`` filled from the cache when known."""


def _bare_user(name: str | None) -> str:
    return (name or "").rsplit("\\", 1)[-1].strip().lower()


def _process_sid(pid: int) -> str | None:
    """SID string of the process token owner (Windows); None when it cannot be read."""
    try:
        import win32api
        import win32con
        import win32security

        h = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        try:
            tok = win32security.OpenProcessToken(h, win32con.TOKEN_QUERY)
            sid = win32security.GetTokenInformation(tok, win32security.TokenUser)[0]
            return win32security.ConvertSidToStringSid(sid)
        finally:
            win32api.CloseHandle(h)
    except Exception:  # noqa: BLE001 - any failure means "unknown owner"
        return None


def resolve_owner(windows_user: str) -> tuple[set[str], set[str]]:
    """(SID strings, lowercase bare user names) of the managed account."""
    names = {_bare_user(windows_user)} - {""}
    sids: set[str] = set()
    try:
        import win32security

        sid, _dom, _t = win32security.LookupAccountName(None, windows_user)
        sids.add(win32security.ConvertSidToStringSid(sid))
    except Exception:  # noqa: BLE001
        log.warning("cannot resolve a SID for the managed user; matching by user name")
    return sids, names


class PsutilSource:
    def __init__(self, owner_sids: set[str], owner_names: set[str], cache: HashCache) -> None:
        self._sids = owner_sids
        self._names = owner_names
        self._cache = cache

    def _is_child(self, pid: int, username: str | None) -> bool:
        if self._sids:
            sid = _process_sid(pid)
            if sid is not None:
                return sid in self._sids
        return _bare_user(username) in self._names

    def list(self) -> list[ProcInfo]:
        out: list[ProcInfo] = []
        attrs = ["pid", "name", "exe", "username", "create_time"]
        for p in psutil.process_iter(attrs):
            try:
                info = p.info
                pid = info["pid"]
                name = info.get("name") or ""
                if not name or not self._is_child(pid, info.get("username")):
                    continue
                exe = info.get("exe") or ""
                out.append(ProcInfo(pid, info.get("create_time") or 0.0, name, exe, self._cache.get(exe) if exe else None))
            except (psutil.Error, OSError, KeyError):
                continue
        return out


def kill_tree(pid: int, create_time: float) -> bool:
    """Kill the process and its children if it is still the same process (PID reuse guard)."""
    try:
        proc = psutil.Process(pid)
        if abs(proc.create_time() - create_time) > 0.01:
            return False
        victims = proc.children(recursive=True) + [proc]
        for v in victims:
            try:
                v.kill()
            except psutil.NoSuchProcess:
                pass
        psutil.wait_procs(victims, timeout=2)
        return True
    except (psutil.Error, OSError):
        return False
