"""Server certificate pinning (trust on first use, by an operator-supplied SHA-256 fingerprint).

At enroll the agent reads the server certificate without verifying it, compares the SHA-256 of
its DER form with ``--cert-sha256`` and, only on a match, stores it as PEM. From then on every
HTTPS and WebSocket connection uses :func:`pinned_context`, which trusts that certificate only.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import socket
import ssl
from urllib.parse import urlsplit

FETCH_TIMEOUT_SEC = 5.0

PIN_MISSING_MSG = "device has no pinned certificate; re-enroll with --cert-sha256"
PIN_UNREADABLE_MSG = "pinned certificate missing or unreadable; re-enroll with --cert-sha256"


class PinMissing(Exception):
    """An https server URL without a pinned certificate: refuse to connect at all."""

    def __init__(self) -> None:
        super().__init__(PIN_MISSING_MSG)


def require_pin(server_url: str, ca_path: str | None) -> str | None:
    """The rule every client (HTTP and WebSocket) applies before connecting.

    https:// needs ``ca_path`` (the pinned certificate) and returns it; there is never a
    fallback to the system trust store. http:// (``--dev`` only) returns None.
    """
    if urlsplit(server_url).scheme.lower() == "http":
        return None
    if not ca_path:
        raise PinMissing()
    return ca_path

_HEX64 = re.compile(r"[0-9a-f]{64}")


def normalize_fingerprint(s: str) -> str:
    """``AB:CD:...`` or ``abcd...`` -> 64 lowercase hex chars. ``ValueError`` if not a SHA-256."""
    v = s.strip().replace(":", "").lower()
    if not _HEX64.fullmatch(v):
        raise ValueError("certificate fingerprint must be 64 hex characters (SHA-256)")
    return v


def fetch_server_cert(host: str, port: int) -> bytes:
    """DER of the certificate the server presents. NOT verified: compare its fingerprint first."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    with socket.create_connection((host, port), timeout=FETCH_TIMEOUT_SEC) as raw:
        with ctx.wrap_socket(raw, server_hostname=host) as tls:
            der = tls.getpeercert(binary_form=True)
    if not der:
        raise ssl.SSLError("server presented no certificate")
    return der


def fingerprint_matches(der: bytes, expected_hex: str) -> bool:
    """Constant-time comparison of SHA-256(der) with ``expected_hex``; False if malformed."""
    try:
        expected = normalize_fingerprint(expected_hex)
    except ValueError:
        return False
    return hmac.compare_digest(hashlib.sha256(der).hexdigest(), expected)


def der_to_pem(der: bytes) -> str:
    return ssl.DER_cert_to_PEM_cert(der)


def pinned_context(pem_path: str) -> ssl.SSLContext:
    """Client context trusting only ``pem_path`` (a pinned leaf, or a CA used as anchor).

    The host name in the server URL must be in the certificate's SAN.
    """
    ctx = ssl.create_default_context(cafile=pem_path)
    ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
    ctx.check_hostname = True
    ctx.verify_mode = ssl.CERT_REQUIRED
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx
