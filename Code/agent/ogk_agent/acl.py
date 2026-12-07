"""DACLs for the data directory: SYSTEM/Administrators full, Users read; DB files admin-only."""
from __future__ import annotations

from pathlib import Path

import ntsecuritycon as con
import win32security

SID_SYSTEM = "S-1-5-18"
SID_ADMINS = "S-1-5-32-544"
SID_USERS = "S-1-5-32-545"

FULL = con.FILE_ALL_ACCESS
READ_EXECUTE = con.FILE_GENERIC_READ | con.FILE_GENERIC_EXECUTE

Entry = tuple[str, int, bool]  # (sid, access mask, inheritable)


def is_db_file(path: Path) -> bool:
    return path.name.lower().startswith("agent.db")


def entries_for(path: Path, is_dir: bool, root: Path) -> list[Entry] | None:
    """The protected DACL to set on ``path``, or None to leave it inheriting from its parent."""
    path, root = Path(path), Path(root)
    if is_dir and path == root:
        return [(SID_SYSTEM, FULL, True), (SID_ADMINS, FULL, True), (SID_USERS, READ_EXECUTE, True)]
    if not is_dir and path.parent == root and is_db_file(path):
        return [(SID_SYSTEM, FULL, False), (SID_ADMINS, FULL, False)]
    return None


def _apply(path: Path, entries: list[Entry]) -> None:
    dacl = win32security.ACL()
    inherit = win32security.OBJECT_INHERIT_ACE | win32security.CONTAINER_INHERIT_ACE
    for sid, mask, inheritable in entries:
        dacl.AddAccessAllowedAceEx(
            win32security.ACL_REVISION, inherit if inheritable else 0, mask,
            win32security.ConvertStringSidToSid(sid),
        )
    win32security.SetNamedSecurityInfo(
        str(path), win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
        None, None, dacl, None,
    )


def secure_data_dir(path: Path) -> None:
    """Create ``path`` and lock down its DACL and that of any ``agent.db*`` files in it."""
    root = Path(path)
    root.mkdir(parents=True, exist_ok=True)
    _apply(root, entries_for(root, True, root))
    for child in root.iterdir():
        entries = entries_for(child, child.is_dir(), root)
        if entries is not None:
            _apply(child, entries)
