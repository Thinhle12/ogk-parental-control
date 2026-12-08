"""Pure app-rule matching (spec 4.1): no psutil, no Windows, no I/O."""
from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from ogk_shared.policy_schema import AppRule

PROTECTED_NAMES = frozenset({
    "explorer.exe", "dwm.exe", "winlogon.exe", "csrss.exe", "sihost.exe", "ctfmon.exe",
    "runtimebroker.exe", "searchhost.exe", "startmenuexperiencehost.exe",
    "shellexperiencehost.exe", "textinputhost.exe", "taskhostw.exe", "fontdrvhost.exe",
    "conhost.exe", "svchost.exe", "services.exe", "lsass.exe", "ogk-agent.exe", "ogk-helper.exe",
})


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
        if name in PROTECTED_NAMES:
            dropped.append(name)
        else:
            kept.append(r)
    return kept, dropped


def decide(rules: list[AppRule], proc: ProcInfo, hash_expected: bool) -> Verdict:
    name = proc.name.lower()
    if name in PROTECTED_NAMES:
        return Verdict.allow
    sha_rules = [r for r in rules if r.sha256]
    if proc.sha256 is not None:
        hits = [r for r in sha_rules if r.sha256 == proc.sha256]
        if hits:  # a hash match is the file's identity: it beats any name-only rule
            return Verdict.block if any(r.action == "block" for r in hits) else Verdict.allow
    named = [r for r in rules if not r.sha256 and r.process_name.lower() == name]
    if any(r.action == "block" for r in named):
        return Verdict.block
    if proc.sha256 is None and hash_expected and sha_rules:
        return Verdict.pending
    return Verdict.allow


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
