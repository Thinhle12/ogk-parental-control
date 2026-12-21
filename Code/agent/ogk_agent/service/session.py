"""WTS adapter: which console session belongs to the child, and launching the helper into it."""
from __future__ import annotations

import logging
import subprocess
import sys
import threading
from pathlib import Path

import win32api
import win32con
import win32process
import win32profile
import win32security
import win32ts

from ogk_agent import paths
from ogk_agent.service.engine import SessionInfo

log = logging.getLogger(__name__)

WTS_SESSION_LOGON = 5
WTS_SESSION_LOGOFF = 6
WTS_SESSION_LOCK = 7
WTS_SESSION_UNLOCK = 8
NO_CONSOLE_SESSION = 0xFFFFFFFF

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SID_SYSTEM = "S-1-5-18"
SID_ADMINS = "S-1-5-32-544"
DESKTOP = "winsta0\\default"


def _bare(name: str) -> str:
    return name.rsplit("\\", 1)[-1].strip().casefold()


def same_user(a: str, b: str) -> bool:
    """Case-insensitive account match ignoring any ``DOMAIN\\`` prefix."""
    return bool(_bare(a)) and _bare(a) == _bare(b)


def helper_security_descriptor(user_sid) -> win32security.SECURITY_DESCRIPTOR:
    """Owner SYSTEM; SYSTEM/Administrators full; the child may only query and wait (no terminate)."""
    system = win32security.ConvertStringSidToSid(SID_SYSTEM)
    admins = win32security.ConvertStringSidToSid(SID_ADMINS)
    dacl = win32security.ACL()
    dacl.AddAccessAllowedAce(win32security.ACL_REVISION, win32con.PROCESS_ALL_ACCESS, system)
    dacl.AddAccessAllowedAce(win32security.ACL_REVISION, win32con.PROCESS_ALL_ACCESS, admins)
    dacl.AddAccessAllowedAce(
        win32security.ACL_REVISION, PROCESS_QUERY_LIMITED_INFORMATION | win32con.SYNCHRONIZE, user_sid
    )
    sd = win32security.SECURITY_DESCRIPTOR()
    sd.SetSecurityDescriptorOwner(system, False)
    sd.SetSecurityDescriptorDacl(True, dacl, False)
    return sd


def helper_command(frozen: bool | None = None) -> list[str]:
    if frozen is None:
        frozen = bool(getattr(sys, "frozen", False))
    if frozen:
        return [str(paths.HELPER_EXE)]
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    return [str(pythonw), "-m", "ogk_agent.helper.main", "--dev"]


def stale_helper_pids(procs, helper_exe: str, session_id: int, session_of) -> list[int]:
    """PIDs of helper processes (same executable) already running in ``session_id``.

    The service launches a helper only when the current one is silent (hung, or its timers
    stopped, e.g. after the system clock jumped back). Without ending that one first the
    child would get two tray icons and two helpers talking to the service."""
    want = helper_exe.casefold()
    out = []
    for p in procs:
        try:
            exe = p.info.get("exe") or ""
            if exe.casefold() == want and session_of(p.pid) == session_id:
                out.append(p.pid)
        except Exception:  # noqa: BLE001 - a process that vanished or is off limits is not ours
            continue
    return out


class WtsSessions:
    """``SessionSource`` backed by the WTS API; lock state comes from SCM session-change events."""

    def __init__(self, windows_user: str, dev: bool = False):
        self._user = windows_user
        self._dev = dev
        self._lock = threading.Lock()
        self._locked: dict[int, bool] = {}

    # ---- OS queries (patched in tests) ----------------------------------

    def _active_session(self) -> int:
        return win32ts.WTSGetActiveConsoleSessionId()

    def _user_of(self, sid: int) -> str:
        try:
            return win32ts.WTSQuerySessionInformation(
                win32ts.WTS_CURRENT_SERVER_HANDLE, sid, win32ts.WTSUserName
            ) or ""
        except win32api.error:
            return ""

    # ---- SessionSource --------------------------------------------------

    def on_session_change(self, event_type: int, session_id: int) -> None:
        with self._lock:
            if event_type == WTS_SESSION_LOCK:
                self._locked[session_id] = True
            elif event_type in (WTS_SESSION_UNLOCK, WTS_SESSION_LOGON, WTS_SESSION_LOGOFF):
                self._locked[session_id] = False

    def child_session(self) -> SessionInfo | None:
        sid = self._active_session()
        if sid == NO_CONSOLE_SESSION:
            return None
        if not same_user(self._user_of(sid), self._user):
            return None
        with self._lock:
            locked = self._locked.get(sid, False)
        return SessionInfo(sid, locked)

    def _end_stale_helpers(self, session_id: int, cmd: list[str]) -> None:
        if not getattr(sys, "frozen", False):
            return  # dev runs use python itself; never kill that
        import psutil

        for pid in stale_helper_pids(psutil.process_iter(["exe"]), cmd[0], session_id,
                                     win32ts.ProcessIdToSessionId):
            try:
                psutil.Process(pid).kill()
                log.warning("ended stale helper pid %s in session %s before relaunching", pid, session_id)
            except Exception:  # noqa: BLE001
                log.exception("could not end stale helper pid %s", pid)

    def launch_helper(self, session_id: int) -> None:
        cmd = helper_command()
        self._end_stale_helpers(session_id, cmd)
        try:
            token = win32ts.WTSQueryUserToken(session_id)
        except win32api.error as e:
            # Never fall back under the real service: a helper started as SYSTEM in session 0
            # would pass the pipe's exe check and could ack locks nobody saw.
            if self._dev and not getattr(sys, "frozen", False):
                log.warning("WTSQueryUserToken(%s) failed (%s); launching helper in the current "
                            "session (dev only)", session_id, e.strerror)
                subprocess.Popen(cmd, close_fds=True)
            else:
                log.error("WTSQueryUserToken(%s) failed (%s); helper not launched",
                          session_id, e.strerror)
            return
        try:
            user_sid = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
            sa = win32security.SECURITY_ATTRIBUTES()
            sa.SECURITY_DESCRIPTOR = helper_security_descriptor(user_sid)
            env = win32profile.CreateEnvironmentBlock(token, False)
            si = win32process.STARTUPINFO()
            si.lpDesktop = DESKTOP
            flags = win32con.CREATE_UNICODE_ENVIRONMENT | win32process.CREATE_NO_WINDOW
            hproc, hthread, pid, _tid = win32process.CreateProcessAsUser(
                token, None, subprocess.list2cmdline(cmd), sa, None, False, flags, env,
                str(Path(cmd[0]).parent), si,
            )
            hthread.Close()
            hproc.Close()
            log.info("launched helper pid %s in session %s", pid, session_id)
        finally:
            token.Close()

    def disconnect(self, session_id: int) -> None:
        win32ts.WTSDisconnectSession(win32ts.WTS_CURRENT_SERVER_HANDLE, session_id, False)
