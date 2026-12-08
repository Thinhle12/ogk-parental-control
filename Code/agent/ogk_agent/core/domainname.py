"""Second-level domain for event subjects (spec 3): never a full host name or URL."""
from __future__ import annotations

import ipaddress
import re

# Common two-level public suffixes; an unknown suffix is treated as a single level.
TWO_LEVEL_SUFFIXES = frozenset({
    "com.vn", "edu.vn", "gov.vn", "org.vn", "net.vn", "ac.vn", "co.uk", "ac.uk", "com.au",
    "co.jp", "com.sg", "co.kr", "com.br", "co.in",
})
_LABEL = re.compile(r"^[a-z0-9_]([a-z0-9_-]{0,61}[a-z0-9_])?$")
_NOT_INTERNET_TLDS = frozenset({"local", "invalid", "arpa", "localhost", "lan", "home", "internal", "test"})


def second_level(name: str) -> str | None:
    """``vi.wikipedia.org`` -> ``wikipedia.org``; None for names that are not internet hosts."""
    name = (name or "").strip().lower().rstrip(".")
    if not name or len(name) > 253 or "." not in name:
        return None
    try:
        ipaddress.ip_address(name)
        return None
    except ValueError:
        pass
    labels = name.split(".")
    if any(not _LABEL.match(x) for x in labels) or labels[-1] in _NOT_INTERNET_TLDS:
        return None
    if ".".join(labels[-2:]) in TWO_LEVEL_SUFFIXES:
        return ".".join(labels[-3:]) if len(labels) >= 3 else None
    return ".".join(labels[-2:])
