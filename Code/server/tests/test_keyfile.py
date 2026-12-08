import base64
import os
import sys

import pytest
from ogk_shared import dpapi

from app.security import keyfile
from app.security.keyfile import KeyUnreadable, load_or_create_key


def test_new_key_file_created_with_mode_0600(tmp_path, monkeypatch):
    modes = []
    real_open = os.open

    def spy(path, flags, mode=0o777, **kw):
        modes.append(mode)
        return real_open(path, flags, mode, **kw)

    monkeypatch.setattr(keyfile.os, "open", spy)
    load_or_create_key(None, tmp_path / "k.b64", 32, label="test key")
    assert modes == [0o600]


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes only")
def test_plain_key_file_mode_tightened_on_read(tmp_path):
    path = tmp_path / "k.b64"
    path.write_text(base64.b64encode(os.urandom(32)).decode())
    path.chmod(0o644)
    load_or_create_key(None, path, 32, label="test key")
    assert path.stat().st_mode & 0o777 == 0o600


def test_dpapi_file_without_dpapi_aborts_untouched(tmp_path, monkeypatch):
    path = tmp_path / "k.b64"
    path.write_text("dpapi:v1:" + base64.b64encode(b"x" * 40).decode())
    before = path.read_bytes()
    monkeypatch.setattr(sys, "platform", "linux")
    with pytest.raises(KeyUnreadable):
        load_or_create_key(None, path, 32, label="test key")
    assert path.read_bytes() == before


def test_failed_replace_leaves_no_temp_file(tmp_path, monkeypatch):
    path = tmp_path / "k.b64"

    def boom(*a, **k):
        raise OSError("replace failed")

    monkeypatch.setattr(keyfile.os, "replace", boom)
    with pytest.raises(OSError):
        load_or_create_key(None, path, 32, label="test key")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.skipif(sys.platform != "win32", reason="rewrite only on Windows")
def test_failed_legacy_rewrite_keeps_original_and_no_temp(tmp_path, monkeypatch):
    raw = os.urandom(32)
    path = tmp_path / "k.b64"
    path.write_text(base64.b64encode(raw).decode())
    before = path.read_bytes()

    def boom(*a, **k):
        raise OSError("replace failed")

    monkeypatch.setattr(keyfile.os, "replace", boom)
    assert load_or_create_key(None, path, 32, label="test key") == raw
    assert path.read_bytes() == before
    assert [p.name for p in tmp_path.iterdir()] == ["k.b64"]


def test_machine_scope_passes_local_machine_flag(monkeypatch):
    seen = []

    class Fake:
        @staticmethod
        def CryptProtectData(data, desc, entropy, reserved, prompt, flags):
            seen.append(flags)
            return b"blob"

    monkeypatch.setattr(dpapi, "_win32crypt", lambda: Fake)
    dpapi.protect(b"x", machine=True)
    dpapi.protect(b"x", machine=False)
    assert seen[0] & 0x4 and not seen[1] & 0x4
