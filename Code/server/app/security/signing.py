import base64
import binascii
import logging
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from app.config import Settings

log = logging.getLogger("ogk.signing")


def load_private_key(settings: Settings) -> Ed25519PrivateKey:
    """Load the signing key: env/b64 first, then key file (generated if missing).

    This is the single plug-in point for a protected key store (e.g. DPAPI) later.
    """
    if settings.signing_key_b64:
        return Ed25519PrivateKey.from_private_bytes(base64.b64decode(settings.signing_key_b64))
    path = Path(settings.signing_key_file)
    if path.exists():
        return Ed25519PrivateKey.from_private_bytes(base64.b64decode(path.read_text().strip()))
    priv = Ed25519PrivateKey.generate()
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = priv.private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    path.write_text(base64.b64encode(raw).decode("ascii"))
    log.warning(
        "Generated a NEW policy signing key at %s. Back it up: agents pin its public key, and losing it "
        "invalidates every enrolled agent.", path.resolve(),
    )
    return priv


def public_key_b64(priv: Ed25519PrivateKey) -> str:
    raw = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode("ascii")


def _message(version: int, canonical: str) -> bytes:
    return f"{version}.{canonical}".encode("utf-8")


def sign_policy(priv: Ed25519PrivateKey, version: int, canonical: str) -> str:
    return priv.sign(_message(version, canonical)).hex()


def verify_policy(public_b64: str, version: int, canonical: str, signature_hex: str) -> bool:
    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(public_b64))
        pub.verify(bytes.fromhex(signature_hex), _message(version, canonical))
    except (InvalidSignature, ValueError, binascii.Error):
        return False
    return True
