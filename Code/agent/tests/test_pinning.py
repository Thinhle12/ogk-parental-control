"""Certificate pinning: fingerprint helpers and a context that trusts one certificate only.

Real TLS on 127.0.0.1 with throw-away self-signed certificates; ssl itself is never mocked.
"""
import hashlib
import socket
import ssl
import threading

import pytest
from certs import make_cert

from ogk_agent.net.pinning import (
    PIN_MISSING_MSG, PinMissing, der_to_pem, fetch_server_cert, fingerprint_matches,
    normalize_fingerprint, pinned_context, require_pin,
)


class TlsServer:
    """Minimal TLS server on an ephemeral 127.0.0.1 port; handshakes, then closes each connection."""

    def __init__(self, cert_path: str, key_path: str):
        self._ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._ctx.load_cert_chain(cert_path, key_path)
        self._sock = socket.create_server(("127.0.0.1", 0))
        self._sock.settimeout(0.1)
        self.port = self._sock.getsockname()[1]
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except (TimeoutError, OSError):
                continue
            with conn:
                conn.settimeout(5)
                try:
                    with self._ctx.wrap_socket(conn, server_side=True) as tls:
                        tls.recv(1)  # wait for the client to finish and close
                except (ssl.SSLError, OSError):
                    pass

    def close(self):
        self._stop.set()
        self._thread.join(5)
        self._sock.close()


@pytest.fixture
def two_servers(tmp_path):
    a = make_cert(tmp_path, "pinned")
    b = make_cert(tmp_path, "other")
    sa, sb = TlsServer(a[0], a[1]), TlsServer(b[0], b[1])
    try:
        yield a, sa, b, sb
    finally:
        sa.close()
        sb.close()


def _handshake(ctx: ssl.SSLContext, port: int, hostname: str) -> None:
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        with ctx.wrap_socket(raw, server_hostname=hostname):
            pass


def test_normalize_accepts_colons_and_uppercase():
    hexed = hashlib.sha256(b"x").hexdigest()
    colon = ":".join(hexed[i:i + 2] for i in range(0, 64, 2)).upper()
    assert normalize_fingerprint(colon) == hexed
    assert normalize_fingerprint(f"  {hexed.upper()} ") == hexed


@pytest.mark.parametrize("bad", ["", "abcd", "0" * 63, "0" * 65, "g" * 64, "0" * 62 + ":::"])
def test_normalize_rejects_bad_length(bad):
    with pytest.raises(ValueError):
        normalize_fingerprint(bad)


def test_fingerprint_matches_true_and_false():
    der = b"\x30\x03\x02\x01\x01"
    good = hashlib.sha256(der).hexdigest()
    assert fingerprint_matches(der, good)
    assert fingerprint_matches(der, good.upper())
    assert not fingerprint_matches(der, hashlib.sha256(b"other").hexdigest())
    assert not fingerprint_matches(der, "nonsense")


def test_der_to_pem_roundtrip():
    der = b"\x30\x03\x02\x01\x01"
    pem = der_to_pem(der)
    assert pem.startswith("-----BEGIN CERTIFICATE-----")
    assert ssl.PEM_cert_to_DER_cert(pem) == der


def test_fetch_server_cert_returns_der_without_verifying(two_servers):
    (_, _, der_a), sa, _, _ = two_servers
    assert fetch_server_cert("127.0.0.1", sa.port) == der_a


def test_pinned_context_trusts_only_pinned_cert(two_servers, tmp_path):
    (pem_a, _, der_a), sa, _, sb = two_servers
    pinned = tmp_path / "pinned_server.pem"
    pinned.write_text(der_to_pem(der_a))
    ctx = pinned_context(str(pinned))
    _handshake(ctx, sa.port, "localhost")
    _handshake(ctx, sa.port, "127.0.0.1")
    with pytest.raises(ssl.SSLCertVerificationError):
        _handshake(ctx, sb.port, "localhost")


def test_pinned_context_checks_hostname(two_servers, tmp_path):
    (pem_a, _, _), sa, _, _ = two_servers
    ctx = pinned_context(pem_a)
    assert ctx.check_hostname and ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN
    with pytest.raises(ssl.SSLCertVerificationError):
        _handshake(ctx, sa.port, "not-in-san.example")


def test_min_tls_1_2(tmp_path):
    pem, _, _ = make_cert(tmp_path, "c")
    assert pinned_context(pem).minimum_version == ssl.TLSVersion.TLSv1_2


@pytest.mark.parametrize("ca", [None, ""])
def test_require_pin_https_without_pin_refuses(ca):
    with pytest.raises(PinMissing) as ei:
        require_pin("https://ogk.lab:8443", ca)
    assert str(ei.value) == PIN_MISSING_MSG
    assert "re-enroll with --cert-sha256" in PIN_MISSING_MSG


def test_require_pin_https_with_pin_and_http_dev():
    assert require_pin("https://ogk.lab:8443", r"C:\x\pinned_server.pem") == r"C:\x\pinned_server.pem"
    assert require_pin("HTTPS://ogk.lab", "p.pem") == "p.pem"
    assert require_pin("http://127.0.0.1:8000", None) is None
