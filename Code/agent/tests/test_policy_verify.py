import base64
from dataclasses import replace

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from ogk_shared.policy_schema import canonical_json

from ogk_agent.net.client import PolicyEnvelope
from ogk_agent.net.policy_verify import PolicyRejected, verify_and_parse
from server_fixtures import default_rules


def _pub(priv):
    raw = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def _env(priv, version=2, rules_json=None):
    rules_json = rules_json or canonical_json(default_rules())
    sig = priv.sign(f"{version}.{rules_json}".encode()).hex()
    return PolicyEnvelope(1, version, rules_json, sig, _pub(priv))


@pytest.fixture
def priv():
    return Ed25519PrivateKey.generate()


def test_verify_ok(priv):
    rules = verify_and_parse(_env(priv), _pub(priv), 2)  # equal version allowed
    assert rules == default_rules()
    assert verify_and_parse(_env(priv), _pub(priv), None) == rules


def test_tampered_rules_rejected(priv):
    env = _env(priv)
    bad = replace(env, rules_json=env.rules_json.replace('"weekday_minutes":60', '"weekday_minutes":600'))
    with pytest.raises(PolicyRejected):
        verify_and_parse(bad, _pub(priv), None)


def test_wrong_key_rejected(priv):
    other = Ed25519PrivateKey.generate()
    with pytest.raises(PolicyRejected):
        verify_and_parse(_env(priv), _pub(other), None)  # envelope's own key is not trusted


def test_older_version_rejected(priv):
    with pytest.raises(PolicyRejected):
        verify_and_parse(_env(priv, version=1), _pub(priv), 2)


def test_non_canonical_rules_json_rejected(priv):
    pretty = canonical_json(default_rules()).replace('{"app_rules"', '{ "app_rules"', 1)
    with pytest.raises(PolicyRejected):
        verify_and_parse(_env(priv, rules_json=pretty), _pub(priv), None)


def test_invalid_schema_rejected(priv):
    with pytest.raises(PolicyRejected):
        verify_and_parse(_env(priv, rules_json='{"x":1}'), _pub(priv), None)
