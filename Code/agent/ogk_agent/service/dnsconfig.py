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
    def set(self, index: int, family: int, servers: list[str]) -> None: ...
    def reset(self, index: int, family: int) -> None: ...
    def flush(self) -> None: ...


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

    def set(self, index: int, family: int, servers: list[str]) -> None:
        addrs = ",".join(f"'{ipaddress.ip_address(s)}'" for s in servers)
        self._run(f"Set-DnsClientServerAddress -InterfaceIndex {int(index)} -ServerAddresses ({addrs})")

    def reset(self, index: int, family: int) -> None:
        self._run(f"Set-DnsClientServerAddress -InterfaceIndex {int(index)} -ResetServerAddresses")

    def flush(self) -> None:
        self._run("Clear-DnsClientCache")


def load_state(path: Path) -> list[dict]:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return [r for r in data if isinstance(r, dict) and "index" in r and "family" in r]
    except (OSError, ValueError, TypeError):
        return []


def save_state(path: Path, rows: list[dict]) -> None:
    path = Path(path)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows), encoding="utf-8")
    os.replace(tmp, path)


def _eligible(row: dict) -> bool:
    alias = row["alias"].lower()
    return not any(p in alias for p in SKIP_ALIAS_PARTS)


class DnsGuard:
    def __init__(self, net: Net, state_path: Path, probe: Callable[[], bool]) -> None:
        self._net = net
        self.state_path = Path(state_path)
        self._probe = probe
        self.degraded = False
        self._lock = threading.RLock()

    def _key(self, r: dict) -> tuple[int, int]:
        return (r["index"], r["family"])

    def apply(self) -> None:
        with self._lock:
            saved = load_state(self.state_path)
            known = {self._key(r) for r in saved}
            changed = False
            for r in self._net.list():
                if not _eligible(r):
                    continue
                loop = LOOPBACK[r["family"]]
                if r["servers"] == [loop]:
                    if self._key(r) not in known:  # was already loopback with no record: treat as automatic
                        saved.append({**r, "servers": [], "static": False})
                        known.add(self._key(r))
                    continue
                if self._key(r) not in known:
                    saved.append(r)
                    known.add(self._key(r))
                    save_state(self.state_path, saved)
                self._net.set(r["index"], r["family"], [loop])
                changed = True
            save_state(self.state_path, saved)
            if changed:
                self._net.flush()

    def restore(self) -> None:
        with self._lock:
            saved = load_state(self.state_path)
            by_key = {self._key(r): r for r in saved}
            changed = False
            for r in self._net.list():
                if not _eligible(r) or r["servers"] != [LOOPBACK[r["family"]]]:
                    continue
                old = by_key.get(self._key(r))
                if old is not None and old["static"] and old["servers"]:
                    self._net.set(r["index"], r["family"], old["servers"])
                else:
                    self._net.reset(r["index"], r["family"])
                changed = True
            if changed:
                self._net.flush()
            try:
                self.state_path.unlink()
            except FileNotFoundError:
                pass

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
