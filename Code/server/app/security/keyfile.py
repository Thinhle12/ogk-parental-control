import base64
import binascii
import logging
import os
import sys
from pathlib import Path

from ogk_shared import dpapi

log = logging.getLogger("ogk.keyfile")


class KeyUnreadable(Exception):
    """A key file exists but cannot be read. It is never overwritten or regenerated."""


def _unreadable(label: str, path: Path, why: str) -> KeyUnreadable:
    return KeyUnreadable(
        f"The {label} file {path} exists but cannot be read ({why}). Start the server with the same "
        f"Windows account that created it, or restore the key from your backup. "
        f"The file was left untouched and no new key was generated."
    )


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.unlink(missing_ok=True)  # stale leftover from a crashed run
    try:
        # Created with 0600 from the start: the key is never readable by others, even briefly.
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="ascii") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _store(path: Path, raw: bytes) -> None:
    if sys.platform == "win32":
        _write(path, dpapi.to_text(dpapi.protect(raw)))
    else:
        _write(path, base64.b64encode(raw).decode("ascii"))


def load_or_create_key(env_b64: str | None, path: Path, size: int, *, label: str) -> bytes:
    """Return a `size`-byte key: env first, then file, else generate and persist.

    An existing file that cannot be read raises KeyUnreadable and is never overwritten.
    """
    path = Path(path)
    if env_b64:
        try:
            raw = base64.b64decode(env_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise KeyUnreadable(f"The {label} from the environment is not valid base64") from exc
        if len(raw) != size:
            raise KeyUnreadable(f"The {label} from the environment must decode to {size} bytes")
        return raw

    if path.exists():
        try:
            text = path.read_text(encoding="ascii").strip()
        except (OSError, UnicodeDecodeError) as exc:
            raise _unreadable(label, path, "cannot read file") from exc
        protected = text.startswith(dpapi.PREFIX)
        try:
            if protected:
                raw = dpapi.unprotect(dpapi.from_text(text))
            else:
                raw = base64.b64decode(text, validate=True)
        except (dpapi.DpapiError, dpapi.DpapiUnavailable, binascii.Error, ValueError) as exc:
            raise _unreadable(label, path, "cannot decrypt or decode") from exc
        if len(raw) != size:
            raise _unreadable(label, path, f"wrong key length, expected {size} bytes")
        if not protected and sys.platform != "win32":
            try:
                os.chmod(path, 0o600)
            except OSError:
                log.warning("Could not restrict permissions of %s file %s to 0600", label, path)
        if not protected and sys.platform == "win32":
            try:
                _store(path, raw)
                log.info("Rewrote %s file %s in DPAPI-protected form", label, path)
            except (OSError, dpapi.DpapiError, dpapi.DpapiUnavailable):
                log.warning("Could not rewrite %s file %s in protected form; kept as is", label, path)
        return raw

    raw = os.urandom(size)
    _store(path, raw)
    log.warning(
        "Generated a NEW %s at %s. Back it up (and prefer supplying it via an environment variable): "
        "losing it cannot be recovered.", label, path.resolve(),
    )
    if sys.platform != "win32":
        log.warning("The %s file %s is stored as plain base64 (mode 0600): DPAPI is unavailable here.", label, path)
    return raw
