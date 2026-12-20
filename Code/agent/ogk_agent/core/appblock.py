"""Pure app-rule matching (spec 4.1): no psutil, no Windows, no I/O."""
from __future__ import annotations

import os
from dataclasses import dataclass
from enum import StrEnum

from ogk_shared.policy_schema import AppRule

PROTECTED_NAMES = frozenset({
    "explorer.exe", "dwm.exe", "winlogon.exe", "csrss.exe", "sihost.exe", "ctfmon.exe",
    "runtimebroker.exe", "searchhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "textinputhost.exe", "taskhostw.exe", "fontdrvhost.exe",
    "conhost.exe", "svchost.exe", "services.exe", "lsass.exe", "ogk-agent.exe", "ogk-helper.exe",
})


_trusted_paths: frozenset[str] = frozenset()
_trusted_dirs: frozenset[str] = frozenset()


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path)) if path else ""


def configure_trust(exact_paths: set[str], dirs: set[str]) -> None:
    """Executables never killed: exact paths (dev Python, the Agent) and whole install dirs."""
    global _trusted_paths, _trusted_dirs
    _trusted_paths = frozenset(_norm(p) for p in exact_paths)
    _trusted_dirs = frozenset(_norm(d) for d in dirs)


def _system_dir() -> str:
    return _norm(os.environ.get("SystemRoot", r"C:\Windows"))


def is_protected(name: str, exe_path: str) -> bool:
    """A protected *name* only counts in a trusted location, so a renamed copy cannot hide.

    Unknown path (access denied) is protected: never kill what we cannot identify.
    """
    path = _norm(exe_path)
    if path and path in _trusted_paths:
        return True
    if name.lower() not in PROTECTED_NAMES:
        return False
    if not path:
        return True
    parent = os.path.dirname(path)
    return parent == _system_dir() or parent.startswith(_system_dir() + os.sep) or parent in _trusted_dirs


@dataclass(frozen=True)
class ProcInfo:
    pid: int
    create_time: float
    name: str
    exe_path: str
    sha256: str | None


class Verdict(StrEnum):
    allow = "allow"
    block = "block"
    pending = "pending"


def effective_rules(rules: list[AppRule]) -> tuple[list[AppRule], list[str]]:
    """Drop rules naming a protected process; return them (lowercase names) for logging."""
    kept: list[AppRule] = []
    dropped: list[str] = []
    for r in rules:
        name = r.process_name.lower()
        if not r.sha256 and name in PROTECTED_NAMES:
            dropped.append(name)
        else:
            kept.append(r)
    return kept, dropped


def decide_rule(rules: list[AppRule], proc: ProcInfo, hash_expected: bool) -> tuple[Verdict, AppRule | None]:
    """The verdict and, when it is ``block``, the rule that caused it (shown to the child)."""
    name = proc.name.lower()
    if is_protected(name, proc.exe_path):
        return Verdict.allow, None
    sha_rules = [r for r in rules if r.sha256]
    if proc.sha256 is not None:
        hits = [r for r in sha_rules if r.sha256 == proc.sha256]
        if hits:  # a hash match is the file's identity: it beats any name-only rule
            blocking = next((r for r in hits if r.action == "block"), None)
            return (Verdict.block, blocking) if blocking else (Verdict.allow, None)
    blocking = next((r for r in rules if not r.sha256 and r.process_name.lower() == name and r.action == "block"), None)
    if blocking:
        return Verdict.block, blocking
    if proc.sha256 is None and hash_expected and sha_rules:
        return Verdict.pending, None
    return Verdict.allow, None


def decide(rules: list[AppRule], proc: ProcInfo, hash_expected: bool) -> Verdict:
    return decide_rule(rules, proc, hash_expected)[0]


class Throttle:
    """At most one ``allow`` per key per window; remembers at most ``max_keys`` keys."""

    def __init__(self, window_sec: float = 30.0, max_keys: int = 256) -> None:
        self._window = window_sec
        self._max = max_keys
        self._last: dict[str, float] = {}

    def allow(self, key: str, now: float) -> bool:
        last = self._last.get(key)
        if last is not None and now - last < self._window:
            return False
        if key not in self._last and len(self._last) >= self._max:
            oldest = min(self._last, key=self._last.__getitem__)
            del self._last[oldest]
        self._last[key] = now
        return True
