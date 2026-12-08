import base64
import sys

import pytest

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.config import Settings
from app.main import create_app
from app.security.keyfile import KeyUnreadable
from app.security.signing import load_private_key, public_key_b64, sign_policy, verify_policy


def _key():
    return Ed25519PrivateKey.generate()


def test_sign_verify_roundtrip():
    priv = _key()
    sig = sign_policy(priv, 1, '{"a":1}')
    assert verify_policy(public_key_b64(priv), 1, '{"a":1}', sig) is True


def test_tampered_json_rejected():
    priv = _key()
    sig = sign_policy(priv, 1, '{"a":1}')
    assert verify_policy(public_key_b64(priv), 1, '{"a":2}', sig) is False


def test_version_is_bound():
    priv = _key()
    sig = sign_policy(priv, 1, "{}")
    assert verify_policy(public_key_b64(priv), 2, "{}", sig) is False


def test_garbage_signature_false():
    pub = public_key_b64(_key())
    assert verify_policy(pub, 1, "{}", "zz") is False


def test_load_key_from_env_b64(settings):
    raw = base64.b64decode(settings.signing_key_b64)
    assert len(raw) == 32
    priv = load_private_key(settings)
    assert priv.private_bytes_raw() == raw
    assert load_private_key(settings).private_bytes_raw() == raw


def test_load_key_generates_and_persists_file(tmp_path):
    path = tmp_path / "sub" / "key.b64"
    s = Settings(signing_key_b64=None, signing_key_file=str(path))
    first = public_key_b64(load_private_key(s))
    assert path.exists()
    assert public_key_b64(load_private_key(s)) == first


def test_create_app_loads_key(client):
    assert client.app.state.private_key is not None


def test_generating_key_file_logs_warning(tmp_path, caplog):
    import logging

    from app.config import Settings
    from app.security.signing import load_private_key

    s = Settings(signing_key_b64=None, signing_key_file=str(tmp_path / "k" / "key.b64"))
    with caplog.at_level(logging.WARNING, logger="ogk.signing"):
        load_private_key(s)
        assert "Generated a NEW policy signing key" in caplog.text
        caplog.clear()
        load_private_key(s)  # second load reads the file: no warning
        assert caplog.text == ""


def _raw_b64():
    raw = Ed25519PrivateKey.generate().private_bytes_raw()
    return raw, base64.b64encode(raw).decode("ascii")


win_only = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")


@win_only
def test_new_key_file_is_dpapi_protected(tmp_path):
    path = tmp_path / "key.b64"
    load_private_key(Settings(signing_key_b64=None, signing_key_file=str(path)))
    assert path.read_text().startswith("dpapi:v1:")


@win_only
def test_legacy_plain_key_file_still_loads_and_is_rewritten(tmp_path):
    raw, b64 = _raw_b64()
    path = tmp_path / "key.b64"
    path.write_text(b64)
    s = Settings(signing_key_b64=None, signing_key_file=str(path))
    assert load_private_key(s).private_bytes_raw() == raw
    assert path.read_text().startswith("dpapi:v1:")
    assert b64 not in path.read_text()
    assert load_private_key(s).private_bytes_raw() == raw


@win_only
def test_unreadable_key_file_aborts_without_overwrite(tmp_path):
    path = tmp_path / "key.b64"
    path.write_text("dpapi:v1:AAAAbroken")
    before = path.read_bytes()
    with pytest.raises(KeyUnreadable):
        load_private_key(Settings(signing_key_b64=None, signing_key_file=str(path)))
    assert path.read_bytes() == before


def test_garbage_plain_key_file_aborts_without_overwrite(tmp_path):
    path = tmp_path / "key.b64"
    path.write_text("!!not base64 or too short")
    before = path.read_bytes()
    with pytest.raises(KeyUnreadable):
        load_private_key(Settings(signing_key_b64=None, signing_key_file=str(path)))
    assert path.read_bytes() == before


def test_env_key_takes_precedence(tmp_path):
    raw, b64 = _raw_b64()
    path = tmp_path / "key.b64"
    load_private_key(Settings(signing_key_b64=None, signing_key_file=str(path)))
    s = Settings(signing_key_b64=b64, signing_key_file=str(path))
    assert load_private_key(s).private_bytes_raw() == raw


def test_create_app_fails_clearly_on_unreadable_key(tmp_path):
    path = tmp_path / "key.b64"
    path.write_text("garbage-not-a-key")
    s = Settings(
        database_url=f"sqlite:///{tmp_path / 'x.db'}", signing_key_b64=None, signing_key_file=str(path)
    )
    with pytest.raises(KeyUnreadable, match="same Windows account"):
        create_app(s)
    assert path.read_text() == "garbage-not-a-key"


def test_data_key_settings_defaults():
    s = Settings()
    assert s.data_key_b64 is None and s.data_key_file == "./data/data_key.b64"
