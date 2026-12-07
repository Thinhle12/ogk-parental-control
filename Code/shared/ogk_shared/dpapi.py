"""Thin wrapper over Windows DPAPI (CryptProtectData / CryptUnprotectData)."""
import base64
import binascii
import sys

PREFIX = "dpapi:v1:"

# CRYPTPROTECT_LOCAL_MACHINE: any account on this machine may decrypt.
_LOCAL_MACHINE = 0x4


class DpapiUnavailable(Exception):
    """DPAPI cannot be used here (not Windows, or pywin32 missing)."""


class DpapiError(Exception):
    """A blob could not be (de)protected or decoded."""


def _win32crypt():
    if sys.platform != "win32":
        raise DpapiUnavailable("DPAPI is only available on Windows")
    try:
        import win32crypt
    except ImportError as exc:
        raise DpapiUnavailable("pywin32 is not installed") from exc
    return win32crypt


def protect(data: bytes, machine: bool = False) -> bytes:
    w = _win32crypt()
    try:
        return bytes(w.CryptProtectData(data, "ogk", None, None, None, _LOCAL_MACHINE if machine else 0))
    except Exception as exc:  # pywintypes.error
        raise DpapiError("DPAPI protect failed") from exc


def unprotect(blob: bytes) -> bytes:
    w = _win32crypt()
    try:
        return bytes(w.CryptUnprotectData(blob, None, None, None, 0)[1])
    except Exception as exc:  # pywintypes.error
        raise DpapiError("DPAPI unprotect failed (wrong account/machine or corrupt data)") from exc


def to_text(blob: bytes) -> str:
    return PREFIX + base64.b64encode(blob).decode("ascii")


def from_text(s: str) -> bytes:
    if not s.startswith(PREFIX):
        raise DpapiError("missing dpapi:v1: prefix")
    try:
        return base64.b64decode(s[len(PREFIX):], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise DpapiError("invalid base64 after dpapi:v1: prefix") from exc
