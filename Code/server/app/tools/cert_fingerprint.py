"""Print the SHA-256 fingerprint (hex of the DER encoding) of a PEM certificate.

Usage: python -m app.tools.cert_fingerprint <cert.pem>

Give the printed value to the agent's ``enroll --cert-sha256``.
"""

import hashlib
import sys
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization


def fingerprint(pem: bytes) -> str:
    cert = x509.load_pem_x509_certificate(pem)
    return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python -m app.tools.cert_fingerprint <cert.pem>", file=sys.stderr)
        return 2
    try:
        pem = Path(args[0]).read_bytes()
    except OSError as exc:
        print(f"cannot read {args[0]}: {exc.strerror or exc}", file=sys.stderr)
        return 2
    try:
        print(fingerprint(pem))
    except ValueError:
        print(f"{args[0]} is not a PEM certificate", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
