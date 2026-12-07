"""DACLs for the data directory: SYSTEM/Administrators full, Users read; ``db`` subfolder admin-only."""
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


DB_SUBDIR = "db"


def entries_for(path: Path, is_dir: bool, root: Path) -> list[Entry] | None:
    """The protected DACL to set on ``path``, or None to leave it inheriting from its parent.

    The database (and its -wal/-shm/-journal siblings, which may hold tokens) lives in
    ``root/db``; that folder's inheritable DACL grants nothing to ordinary users, so files
    SQLite creates there later are protected too.
    """
    path, root = Path(path), Path(root)
    if not is_dir:
        return None
    if path == root:
        return [(SID_SYSTEM, FULL, True), (SID_ADMINS, FULL, True), (SID_USERS, READ_EXECUTE, True)]
    if path == root / DB_SUBDIR:
        return [(SID_SYSTEM, FULL, True), (SID_ADMINS, FULL, True)]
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
    """Create ``path`` and ``path/db`` and set their protected DACLs (call before opening the DB)."""
    root = Path(path)
    db = root / DB_SUBDIR
    db.mkdir(parents=True, exist_ok=True)
    _apply(root, entries_for(root, True, root))
    # Protected + inheritable: SetNamedSecurityInfo also re-propagates to existing children.
    _apply(db, entries_for(db, True, root))
