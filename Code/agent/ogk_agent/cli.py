"""``ogk-agent`` command line: install/uninstall, enroll, run-console, status.

Exit codes: 0 OK, 2 bad arguments / not allowed, 3 rejected by the server.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import signal
import sys
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

import httpx

from ogk_agent import acl, paths
from ogk_agent.core.clock import LOCAL_TZ
from ogk_agent.net.client import ApiError, NetworkError, claim, make_http
from ogk_agent.service.dnsconfig import PowerShellNet
from ogk_agent.net.pinning import (
    der_to_pem, fetch_server_cert, fingerprint_matches, normalize_fingerprint,
)
from ogk_agent.store.repo import Device, Store

SID_ADMINS = "S-1-5-32-544"
ERROR_SERVICE_DOES_NOT_EXIST = 1060
ERROR_SERVICE_EXISTS = 1073
SERVICE_NAME = "OGKAgent"
DISPLAY_NAME = "OGK Agent"


class _ArgError(Exception):
    pass


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # never sys.exit from inside main()
        self.print_usage(sys.stderr)
        raise _ArgError(message)


# ---- OS helpers (patched in tests) -------------------------------------

def is_user_admin() -> bool:
    import ctypes

    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError):
        return False


def local_groups(user: str) -> list[str]:
    """Local groups of ``user`` (direct and indirect). LookupError if the account is unknown."""
    import pywintypes
    import win32net

    try:
        return list(win32net.NetUserGetLocalGroups(None, user))  # a DOMAIN\user name is accepted as-is
    except pywintypes.error as e:
        raise LookupError(f"{user}: {e.strerror}") from e


def admin_group_name() -> str:
    import win32security

    try:
        sid = win32security.ConvertStringSidToSid(SID_ADMINS)
        return win32security.LookupAccountSid(None, sid)[0]
    except Exception:  # noqa: BLE001
        return "Administrators"


def is_admin_group_member(groups: list[str], admin_name: str | None = None) -> bool:
    names = {"administrators", (admin_name or admin_group_name()).casefold()}
    return any(g.casefold() in names for g in groups)


def machine_guid() -> str:
    import winreg

    with winreg.OpenKey(
        winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
        winreg.KEY_READ | winreg.KEY_WOW64_64KEY,
    ) as k:
        return str(winreg.QueryValueEx(k, "MachineGuid")[0])


def fingerprint() -> str:
    raw = machine_guid() + os.environ.get("COMPUTERNAME", "")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def failure_actions() -> dict:
    """SERVICE_CONFIG_FAILURE_ACTIONS: restart after 5 s on the 1st, 2nd and later failures."""
    import win32service

    return {
        "ResetPeriod": 86400,
        "RebootMsg": "",
        "Command": "",
        "Actions": [(win32service.SC_ACTION_RESTART, 5000)] * 3,
    }


def secure_dirs() -> None:
    """Create DATA_DIR and its db subfolder with their protected DACLs."""
    acl.secure_data_dir(paths.DATA_DIR)


def _install_service() -> None:
    import win32service
    import win32serviceutil

    from ogk_agent.service.winsvc import DESCRIPTION, OgkService

    if getattr(sys, "frozen", False):
        win32serviceutil.InstallService(
            None, SERVICE_NAME, DISPLAY_NAME, startType=win32service.SERVICE_AUTO_START,
            exeName=f'"{sys.executable}"', description=DESCRIPTION,
        )
    else:
        win32serviceutil.InstallService(
            win32serviceutil.GetServiceClassString(OgkService), SERVICE_NAME, DISPLAY_NAME,
            startType=win32service.SERVICE_AUTO_START, description=DESCRIPTION,
        )
    scm = win32service.OpenSCManager(None, None, win32service.SC_MANAGER_ALL_ACCESS)
    try:
        hs = win32service.OpenService(scm, SERVICE_NAME, win32service.SERVICE_ALL_ACCESS)
        try:
            win32service.ChangeServiceConfig2(
                hs, win32service.SERVICE_CONFIG_FAILURE_ACTIONS, failure_actions()
            )
            # Also restart when run_agent exits with a non-zero code.
            win32service.ChangeServiceConfig2(
                hs, win32service.SERVICE_CONFIG_FAILURE_ACTIONS_FLAG, True
            )
        finally:
            win32service.CloseServiceHandle(hs)
    finally:
        win32service.CloseServiceHandle(scm)


def _uninstall_service() -> None:
    import pywintypes
    import win32serviceutil

    try:
        win32serviceutil.StopService(SERVICE_NAME)
        win32serviceutil.WaitForServiceStatus(SERVICE_NAME, 1, 30)  # SERVICE_STOPPED
    except pywintypes.error:
        pass  # not running
    win32serviceutil.RemoveService(SERVICE_NAME)


# ---- commands -----------------------------------------------------------

def _err(msg: str) -> None:
    print(f"error: {msg}", file=sys.stderr)


def _cmd_install(args) -> int:
    if not is_user_admin():
        _err("install requires an elevated Administrator prompt")
        return 2
    import pywintypes

    try:
        _install_service()
    except pywintypes.error as e:
        if e.winerror == ERROR_SERVICE_EXISTS:
            _err(f"service {SERVICE_NAME} is already installed; run 'ogk-agent uninstall' first")
            return 2
        raise
    secure_dirs()
    print(f"service {SERVICE_NAME} installed (automatic start, restart on failure)")
    return 0


def _cmd_uninstall(args) -> int:
    if not is_user_admin():
        _err("uninstall requires an elevated Administrator prompt")
        return 2
    import pywintypes

    try:
        _uninstall_service()
    except pywintypes.error as e:
        if e.winerror == ERROR_SERVICE_DOES_NOT_EXIST:
            _err(f"service {SERVICE_NAME} is not installed")
            return 2
        raise
    print(f"service {SERVICE_NAME} removed")
    try:
        _restore_dns()  # the service restores on stop too; this covers a service that was killed
    except Exception as e:  # noqa: BLE001
        _err(f"warning: could not restore DNS ({e}); run 'ogk-agent dns-restore'")
    return 0


def _write_atomic(path: Path, data: bytes) -> None:
    """Replace ``path`` with ``data`` via a temp file in the same folder; never leaves a .tmp."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _parse_server(url: str) -> tuple[str, str, int] | None:
    """(scheme, host, port) of an http(s) URL with a valid port and IDNA host, else None."""
    try:
        parts = urlsplit(url)
        scheme = parts.scheme.lower()
        host = parts.hostname
        if scheme not in ("http", "https") or not host:
            return None
        port = parts.port or (443 if scheme == "https" else 80)  # ValueError if out of range
        host.encode("idna")  # UnicodeError for an empty or over-long label
    except (ValueError, UnicodeError):
        return None
    return scheme, host, port


def _enroll_transport(args) -> tuple[str | None, str | None] | int:
    """Validate scheme/pinning flags -> (normalized fingerprint or None, plain CA or None).

    Returns an exit code (2) on a usage error. Nothing is sent anywhere here.
    """
    parsed = _parse_server(args.server)
    if parsed is None:
        _err("--server must be an http(s):// URL with a valid host and port")
        return 2
    scheme = parsed[0]
    if args.ca and args.cert_sha256 is not None:
        _err("use either --cert-sha256 (pinning) or --dev --ca (lab CA), not both")
        return 2
    if args.ca and not args.dev:
        _err("--ca is only for --dev; pin the server with --cert-sha256")
        return 2
    if scheme == "http":
        if not args.dev:
            _err("http:// sends tokens unencrypted; use https:// with --cert-sha256 (or --dev for a lab)")
            return 2
        return None, None
    if args.dev and args.ca:
        return None, str(Path(args.ca).resolve())
    if args.cert_sha256 is None:
        _err("https:// requires --cert-sha256 (SHA-256 of the server certificate)")
        return 2
    try:
        return normalize_fingerprint(args.cert_sha256), None
    except ValueError as e:
        _err(f"--cert-sha256: {e}")
        return 2


def _cmd_enroll(args, http_factory) -> int:
    if not is_user_admin():
        _err("enroll requires an elevated Administrator prompt")
        return 2
    try:
        groups = local_groups(args.windows_user)
    except LookupError as e:
        _err(f"unknown Windows user: {e}")
        return 2
    if is_admin_group_member(groups):
        _err(f"{args.windows_user} is a local Administrator; use a standard account for the child")
        return 2
    checked = _enroll_transport(args)
    if isinstance(checked, int):
        return checked
    pin, ca = checked
    der = None
    if pin is not None:
        # TOFU by fingerprint: read the certificate unverified, but send nothing (no pairing
        # code) until its SHA-256 matches what the operator copied from the server.
        _, host, port = _parse_server(args.server)
        try:
            der = fetch_server_cert(host, port)
        except (OSError, ValueError, UnicodeError) as e:
            _err(f"cannot reach server: {e}")
            return 3
        if not fingerprint_matches(der, pin):
            _err("server certificate SHA-256 does not match --cert-sha256; nothing sent, nothing saved")
            return 3
    try:
        secure_dirs()  # before the pinned cert, the DB (and its -wal) are written
    except Exception as e:  # noqa: BLE001
        # Never write tokens into a folder whose DACL may not be locked down.
        _err(f"cannot secure {paths.DB_DIR} ({e}); nothing saved")
        return 2
    previous_pem = None
    if der is not None:
        pem_path = paths.PINNED_CERT
        previous_pem = pem_path.read_bytes() if pem_path.exists() else None
        _write_atomic(pem_path, der_to_pem(der).encode("ascii"))
        ca = str(pem_path)
    rc = 1
    try:
        rc = _claim_and_save(args, http_factory, ca)
    finally:
        if rc != 0 and der is not None:
            # Failed enroll: restore the pin of the previous enrollment (or leave none).
            try:
                if previous_pem is None:
                    paths.PINNED_CERT.unlink(missing_ok=True)
                else:
                    _write_atomic(paths.PINNED_CERT, previous_pem)
            except OSError as e:  # keep the original exit code
                _err(f"could not restore {paths.PINNED_CERT} ({e})")
    return rc


def _claim_and_save(args, http_factory, ca: str | None) -> int:
    http = http_factory(args.server, ca)
    try:
        res = claim(http, args.code, fingerprint(),
                    args.device_name or os.environ.get("COMPUTERNAME", "PC"),
                    args.child_name, args.birth_year)
    except ApiError as e:
        _err(f"server rejected enrollment: {e.error_code or e.status}")
        return 3
    except NetworkError as e:
        _err(f"cannot reach server: {e}")
        return 3
    finally:
        http.close()
    if args.server_pubkey is not None and args.server_pubkey != res.server_public_key:
        _err("server public key does not match --server-pubkey; nothing saved")
        return 3
    store = Store(paths.DB_PATH)
    try:
        store.save_device(Device(
            args.server, ca, res.device_id, res.child_id, res.access_token, res.refresh_token,
            res.access_expires_at, res.server_public_key, datetime.now(timezone.utc), "enrolled",
            args.windows_user,
        ))
    finally:
        store.close()
    print(f"enrolled: device_id={res.device_id} child_id={res.child_id}")
    return 0


def _cmd_run_console(args, http_factory) -> int:
    from ogk_agent.service.main import run_agent

    stop = threading.Event()
    previous = signal.signal(signal.SIGINT, lambda *_: stop.set())
    try:
        run_agent(stop, dev=args.dev, http_factory=http_factory)
    except SystemExit as e:
        return int(e.code or 0)
    finally:
        signal.signal(signal.SIGINT, previous)
    return 0


def _cmd_hash(args) -> int:

    h = hashlib.sha256()
    try:
        with open(args.path, "rb") as f:
            while block := f.read(1024 * 1024):
                h.update(block)
    except OSError as e:
        print(f"error: cannot read {args.path}: {e.strerror or e}", file=sys.stderr)
        return 2
    print(f"sha256: {h.hexdigest()}")
    print(f"name: {os.path.basename(args.path).lower()}")
    return 0


def dns_state_path() -> Path:
    return paths.DB_DIR / "dns_saved.json"


def _restore_dns() -> None:
    from ogk_agent.service.dnsconfig import DnsGuard

    DnsGuard(PowerShellNet(), dns_state_path(), probe=lambda: True).restore()


def _cmd_dns_restore(args) -> int:
    if not is_user_admin():
        _err("dns-restore requires an elevated Administrator prompt")
        return 2
    try:
        _restore_dns()
    except Exception as e:  # noqa: BLE001 - tell the operator, do not hide a failed restore
        _err(f"could not restore DNS: {e}")
        return 1
    print("DNS settings restored")
    return 0


def _cmd_status(args) -> int:
    if not paths.DB_PATH.exists():
        print("device: not enrolled")
        return 0
    store = Store(paths.DB_PATH)
    dev = store.get_device()
    if dev is None:
        print("device: not enrolled")
        return 0
    policy = store.get_policy()
    usage = store.get_usage(datetime.now(LOCAL_TZ).date())
    print(f"device state: {dev.state}")
    if dev.state == "unenrolled":
        print("hint: re-enroll this device (ogk-agent enroll ...)")
    print(f"device_id: {dev.device_id}  child_id: {dev.child_id}")
    print(f"windows_user: {dev.windows_user}")
    print(f"server_url: {dev.server_url}")
    print(f"policy version: {policy.version if policy else 'none'}")
    print(f"used today: {int(usage.used_sec // 60)} min")
    print(f"queued events: {len(store.peek_events(1_000_000))}")
    print(f"last_successful_sync_at: {store.get_state('last_successful_sync_at') or 'never'}")
    return 0


def _parser() -> argparse.ArgumentParser:
    p = _Parser(prog="ogk-agent", description="OGK agent")
    sub = p.add_subparsers(dest="command", parser_class=_Parser)
    sub.add_parser("install", help="install the Windows service (Administrator)")
    sub.add_parser("uninstall", help="stop and remove the Windows service (Administrator)")
    e = sub.add_parser("enroll", help="pair this PC with the server")
    e.add_argument("--server", required=True)
    e.add_argument("--code", required=True)
    e.add_argument("--windows-user", required=True)
    e.add_argument("--cert-sha256", help="SHA-256 of the server certificate (hex, ':' allowed)")
    e.add_argument("--ca", help="with --dev: plain CA file for https (no pinning)")
    e.add_argument("--dev", action="store_true", help="lab only: allow http:// or --ca")
    e.add_argument("--device-name")
    e.add_argument("--child-name")
    e.add_argument("--birth-year", type=int)
    e.add_argument("--server-pubkey")
    r = sub.add_parser("run-console", help="run the agent in this console")
    r.add_argument("--dev", action="store_true", help="no helper-exe check on the pipe")
    sub.add_parser("status", help="show local state (never tokens)")
    sub.add_parser("dns-restore", help="put the machine's DNS back as it was (Administrator)")
    h = sub.add_parser("hash", help="print the SHA-256 of an executable, for app rules")
    h.add_argument("path")
    return p


def main(
    argv: list[str] | None = None,
    http_factory: Callable[[str, str | None], httpx.Client] = make_http,
) -> int:
    try:
        args = _parser().parse_args(argv)
    except _ArgError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except SystemExit as e:  # --help
        return int(e.code or 0)
    if args.command is None:
        _parser().print_usage(sys.stderr)
        return 2
    if args.command == "install":
        return _cmd_install(args)
    if args.command == "uninstall":
        return _cmd_uninstall(args)
    if args.command == "enroll":
        return _cmd_enroll(args, http_factory)
    if args.command == "run-console":
        return _cmd_run_console(args, http_factory)
    if args.command == "dns-restore":
        return _cmd_dns_restore(args)
    if args.command == "hash":
        return _cmd_hash(args)
    return _cmd_status(args)


def entry() -> None:
    """Process entry: the SCM starts the frozen exe with no arguments to host the service."""
    if getattr(sys, "frozen", False) and len(sys.argv) == 1:
        from ogk_agent.service.winsvc import dispatch

        dispatch()
        return
    sys.exit(main())


if __name__ == "__main__":
    entry()
