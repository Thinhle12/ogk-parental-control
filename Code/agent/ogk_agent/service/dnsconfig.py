"""Point the machine's DNS at the local proxy and put it back (spec 4.6).

``DnsGuard`` holds the logic and is tested with a fake network layer. ``PowerShellNet`` is the real
layer: it calls the built-in DnsClient cmdlets, so no extra dependency is needed.
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import subprocess
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

log = logging.getLogger(__name__)

LOOPBACK = {4: "127.0.0.1", 6: "::1"}
FALLBACK_UPSTREAMS = [("1.1.1.1", 53), ("8.8.8.8", 53)]
SKIP_ALIAS_PARTS = ("loopback", "isatap", "teredo", "6to4")
CHECK_SEC = 30.0

_LIST_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$guids = @{}
Get-NetAdapter | ForEach-Object { $guids[[int]$_.ifIndex] = "$($_.InterfaceGuid)" }
$rows = foreach ($a in Get-DnsClientServerAddress) {
  $guid = $guids[[int]$a.InterfaceIndex]
  if (-not $guid) { continue }
  $v4 = ($a.AddressFamily -eq 2)
  $base = if ($v4) { 'Tcpip' } else { 'Tcpip6' }
  $k = Get-ItemProperty -Path "HKLM:\SYSTEM\CurrentControlSet\Services\$base\Parameters\Interfaces\$guid" -ErrorAction SilentlyContinue
  [pscustomobject]@{ index = [int]$a.InterfaceIndex; alias = $a.InterfaceAlias; guid = $guid;
    family = $(if ($v4) { 4 } else { 6 }); servers = @($a.ServerAddresses); static = [bool]$k.NameServer }
}
@($rows) | ConvertTo-Json -Compress
"""


class Net(Protocol):
    def list(self) -> list[dict]: ...
    def run_ops(self, ops: list[tuple]) -> None:
        """Run ("set", index, family, servers) / ("reset", index, family) ops, then flush, in one go."""


def adapters_from_json(text: str) -> list[dict]:
    text = (text or "").strip()
    if not text:
        return []
    data = json.loads(text)
    if isinstance(data, dict):
        data = [data]
    out = []
    for r in data or []:
        servers = r.get("servers") or []
        if isinstance(servers, str):
            servers = [servers]
        out.append({"index": int(r["index"]), "alias": str(r.get("alias", "")), "guid": str(r.get("guid", "")),
                    "family": int(r["family"]), "servers": [str(s) for s in servers], "static": bool(r.get("static"))})
    return out


class PowerShellNet:
    def _run(self, script: str) -> str:
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True, text=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if proc.returncode != 0:
            raise RuntimeError(f"powershell failed: {proc.stderr.strip()[:300]}")
        return proc.stdout

    def list(self) -> list[dict]:
        return adapters_from_json(self._run(_LIST_SCRIPT))

    def run_ops(self, ops: list[tuple]) -> None:
        """One PowerShell process for all changes; every op is tried even if an earlier one failed."""
        lines = []
        for op in ops:
            if op[0] == "set":
                addrs = ",".join(f"'{ipaddress.ip_address(a)}'" for a in op[3])
                cmd = f"Set-DnsClientServerAddress -InterfaceIndex {int(op[1])} -ServerAddresses ({addrs})"
            else:
                cmd = f"Set-DnsClientServerAddress -InterfaceIndex {int(op[1])} -ResetServerAddresses"
            lines.append(f"try {{ {cmd} -ErrorAction Stop }} catch {{ $failed = $true }}")
        lines.append("try { Clear-DnsClientCache } catch { }")
        script = "$failed = $false\n" + "\n".join(lines) + "\nif ($failed) { exit 1 }"
        self._run(script)


def _backup(path: Path) -> Path:
    return Path(str(path) + ".bak")


def _read_state(path: Path) -> list[dict] | None:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return [r for r in data if isinstance(r, dict) and "index" in r and "family" in r]
    except (OSError, ValueError, TypeError):
        return None


def load_state(path: Path) -> list[dict]:
    """The saved original DNS; falls back to the backup copy when the main file is lost or corrupt."""
    for p in (Path(path), _backup(Path(path))):
        rows = _read_state(p)
        if rows is not None:
            return rows
    return []


def clear_state(path: Path) -> None:
    for p in (Path(path), _backup(Path(path))):
        try:
            p.unlink()
        except FileNotFoundError:
            pass


def save_state(path: Path, rows: list[dict]) -> None:
    path = Path(path)
    for target in (path, _backup(path)):
        tmp = target.with_suffix(target.suffix + ".tmp")
        tmp.write_text(json.dumps(rows), encoding="utf-8")
        os.replace(tmp, target)


def _is_loopback(addr: str) -> bool:
    try:
        return ipaddress.ip_address(addr).is_loopback
    except ValueError:
        return False


def _eligible(row: dict) -> bool:
    alias = row["alias"].lower()
    return not any(p in alias for p in SKIP_ALIAS_PARTS)


class DnsGuard:
    def __init__(self, net: Net, state_path: Path, probe: Callable[[], bool]) -> None:
        self._net = net
        self.state_path = Path(state_path)
        self._probe = probe
        self.degraded = False
        self.use_v6 = True
        self._lock = threading.RLock()

    def _key(self, r: dict) -> tuple[int, int]:
        return (r["index"], r["family"])

    @staticmethod
    def _original(r: dict) -> dict:
        """An adapter's original DNS without any loopback entry (never record our own address)."""
        servers = [x for x in r["servers"] if not _is_loopback(x)]
        return {**r, "servers": servers, "static": bool(r["static"] and servers)}

    def apply(self) -> None:
        with self._lock:
            saved = load_state(self.state_path)
            known = {self._key(r) for r in saved}
            ops: list[tuple] = []
            for r in self._net.list():
                if not _eligible(r) or (r["family"] == 6 and not self.use_v6):
                    continue
                loop = LOOPBACK[r["family"]]
                if r["servers"] == [loop]:
                    if self._key(r) not in known:  # loopback with no record: assume it was automatic
                        saved.append({**r, "servers": [], "static": False})
                        known.add(self._key(r))
                    continue
                if self._key(r) not in known:
                    saved.append(self._original(r))
                    known.add(self._key(r))
                ops.append(("set", r["index"], r["family"], [loop]))
            save_state(self.state_path, saved)  # before any change, so a crash is recoverable
            if ops:
                self._net.run_ops(ops)

    def restore(self) -> None:
        with self._lock:
            by_key = {self._key(r): r for r in load_state(self.state_path)}
            ops: list[tuple] = []
            for r in self._net.list():
                if not _eligible(r) or not r["servers"] or not all(_is_loopback(x) for x in r["servers"]):
                    continue
                old = by_key.get(self._key(r))
                if old is not None and old["static"] and old["servers"]:
                    ops.append(("set", r["index"], r["family"], old["servers"]))
                else:
                    ops.append(("reset", r["index"], r["family"]))
            if ops:
                self._net.run_ops(ops)  # raises when any op failed: the state file is then kept
            clear_state(self.state_path)

    def check(self) -> None:
        with self._lock:
            if not self._probe():
                if not self.degraded:
                    log.error("DNS proxy not answering; restoring the machine's own DNS until it recovers")
                    self.restore()
                    self.degraded = True
                return
            if self.degraded:
                log.warning("DNS proxy answering again; pointing DNS back at it")
                self.degraded = False
            self.apply()

    def upstream_servers(self) -> list[tuple[str, int]]:
        rows = load_state(self.state_path) or self._net.list()
        out: list[tuple[str, int]] = []
        for r in rows:
            for s in r["servers"]:
                try:
                    ip = ipaddress.ip_address(s)
                except ValueError:
                    continue
                if ip.version == 4 and not ip.is_loopback and (str(ip), 53) not in out:
                    out.append((str(ip), 53))
        return out + [u for u in FALLBACK_UPSTREAMS if u not in out]

    def run(self, stop: threading.Event, interval: float = CHECK_SEC) -> None:
        while not stop.is_set():
            try:
                self.check()
            except Exception:  # noqa: BLE001 - a failed pass is retried on the next interval
                log.exception("dns guard check failed")
            stop.wait(interval)
