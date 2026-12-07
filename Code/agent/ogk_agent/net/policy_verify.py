"""Verify a signed policy envelope against the pinned server key."""
from __future__ import annotations

import base64
import binascii

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from pydantic import ValidationError

from ogk_shared.policy_schema import PolicyRules, canonical_json

from ogk_agent.net.client import PolicyEnvelope


class PolicyRejected(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def verify_and_parse(
    env: PolicyEnvelope, pinned_pubkey_b64: str, current_version: int | None
) -> PolicyRules:
    try:
        pub = Ed25519PublicKey.from_public_bytes(base64.b64decode(pinned_pubkey_b64))
        pub.verify(
            bytes.fromhex(env.signature), f"{env.version}.{env.rules_json}".encode("utf-8")
        )
    except (InvalidSignature, ValueError, binascii.Error):
        raise PolicyRejected("bad_signature") from None
    try:
        rules = PolicyRules.model_validate_json(env.rules_json)
    except ValidationError:
        raise PolicyRejected("invalid_rules") from None
    if canonical_json(rules) != env.rules_json:
        raise PolicyRejected("non_canonical")
    if current_version is not None and env.version < current_version:
        raise PolicyRejected("older_version")
    return rules
