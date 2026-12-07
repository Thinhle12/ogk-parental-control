"""AES-256-GCM encryption of selected database columns.

Stored form: ``enc:v1:`` + base64(nonce 12 B || ciphertext || tag 16 B). The nonce is random per write and
the AAD is the column label ``"<table>.<column>"``, so a ciphertext copied into another column fails to
decrypt. Values without the prefix are legacy plaintext and are returned unchanged until
``python -m app.tools.encrypt_existing`` rewrites them.

The key is process-wide (one server worker, one data key) and is set by ``create_app``.
Error messages name the column only: never the key or any plaintext.
"""

import base64
import binascii
import os
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import Integer, Text, text
from sqlalchemy.types import TypeDecorator

from app.config import Settings
from app.security.keyfile import KeyUnreadable, load_or_create_key

PREFIX = "enc:v1:"
KEY_SIZE = 32
_NONCE = 12
_TAG = 16
DATA_KEY_LABEL = "data encryption key"
# Every column stored as ``enc:v1:...`` (table -> columns).
ENCRYPTED_COLUMNS: dict[str, tuple[str, ...]] = {
    "children": ("name", "birth_year"),
    "child_requests": ("message", "response_message"),
    "audit_logs": ("old_value_json", "new_value_json"),
}
DATA_KEY_MISSING_MSG = (
    "data key missing but database holds encrypted data; restore the key file or set OGK_DATA_KEY_B64"
)

_aead: AESGCM | None = None


class FieldCryptError(Exception):
    """A column value cannot be encrypted or decrypted (no key, wrong key, tampered or misplaced)."""


def set_key(key: bytes) -> None:
    global _aead
    if not isinstance(key, bytes) or len(key) != KEY_SIZE:
        raise FieldCryptError(f"The data encryption key must be {KEY_SIZE} bytes")
    _aead = AESGCM(key)


def db_holds_encrypted_data(conn) -> bool:
    """True if any encrypted column of the database on ``conn`` holds an ``enc:v1:`` value."""
    for table, cols in ENCRYPTED_COLUMNS.items():
        for col in cols:
            if conn.execute(
                text(f"SELECT 1 FROM {table} WHERE substr({col}, 1, :n) = :p LIMIT 1"),
                {"n": len(PREFIX), "p": PREFIX},
            ).first():
                return True
    return False


def load_data_key(settings: Settings, engine=None) -> bytes:
    """Env ``OGK_DATA_KEY_B64`` first, then ``data_key_file``; generated and saved if neither exists.

    With ``engine``, a new key is never generated over a database that already holds encrypted
    values (the old key file was lost): that raises ``KeyUnreadable`` and changes nothing.
    """
    if (engine is not None and not settings.data_key_b64
            and not Path(settings.data_key_file).exists()):
        with engine.connect() as conn:
            if db_holds_encrypted_data(conn):
                raise KeyUnreadable(DATA_KEY_MISSING_MSG)
    return load_or_create_key(
        settings.data_key_b64, Path(settings.data_key_file), KEY_SIZE, label=DATA_KEY_LABEL
    )


def _cipher() -> AESGCM:
    if _aead is None:
        raise FieldCryptError("The data encryption key is not loaded")
    return _aead


def is_encrypted(stored: object) -> bool:
    return isinstance(stored, str) and stored.startswith(PREFIX)


def encrypt_value(label: str, plaintext: str) -> str:
    nonce = os.urandom(_NONCE)
    blob = nonce + _cipher().encrypt(nonce, plaintext.encode("utf-8"), label.encode("utf-8"))
    return PREFIX + base64.b64encode(blob).decode("ascii")


def decrypt_value(label: str, stored: str) -> str:
    if not is_encrypted(stored):
        return stored
    try:
        blob = base64.b64decode(stored[len(PREFIX):], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise FieldCryptError(f"Encrypted value in {label} is not valid base64") from exc
    if len(blob) < _NONCE + _TAG:
        raise FieldCryptError(f"Encrypted value in {label} is truncated")
    try:
        plain = _cipher().decrypt(blob[:_NONCE], blob[_NONCE:], label.encode("utf-8"))
    except InvalidTag as exc:
        raise FieldCryptError(
            f"Cannot decrypt {label}: wrong data key, tampered value, or value from another column"
        ) from exc
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise FieldCryptError(f"Decrypted value in {label} is not UTF-8") from exc


class EncryptedText(TypeDecorator):
    """A text column stored encrypted; ``label`` (``"<table>.<column>"``) is the AAD."""

    impl = Text
    cache_ok = True

    def __init__(self, label: str):
        super().__init__()
        self.label = label

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return encrypt_value(self.label, value)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return decrypt_value(self.label, value)


class EncryptedInt(TypeDecorator):
    """An integer stored as the encrypted decimal string. Legacy plain integers read back as ``int``.

    On SQLite the existing INTEGER-affinity column keeps the ``enc:v1:...`` text as TEXT (it is not numeric),
    so no schema change is needed; the DDL type stays INTEGER for new databases too.
    """

    impl = Integer
    cache_ok = True

    def __init__(self, label: str):
        super().__init__()
        self.label = label

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        return encrypt_value(self.label, str(int(value)))

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if isinstance(value, int):
            return value
        text = decrypt_value(self.label, value)
        try:
            return int(text)
        except ValueError as exc:
            raise FieldCryptError(f"Value in {self.label} is not an integer") from exc
