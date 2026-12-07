import sys

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="DPAPI is Windows-only")

from ogk_shared import dpapi  # noqa: E402


def test_roundtrip_user_scope():
    blob = dpapi.protect(b"secret-bytes")
    assert dpapi.unprotect(blob) == b"secret-bytes"


def test_roundtrip_machine_scope():
    blob = dpapi.protect(b"machine-secret", machine=True)
    assert dpapi.unprotect(blob) == b"machine-secret"


def test_blob_does_not_contain_plaintext():
    assert b"very-secret-plaintext" not in dpapi.protect(b"very-secret-plaintext")


def test_unprotect_garbage_raises():
    with pytest.raises(dpapi.DpapiError):
        dpapi.unprotect(b"not a dpapi blob at all")


def test_text_roundtrip_has_prefix():
    text = dpapi.to_text(dpapi.protect(b"abc"))
    assert text.startswith(dpapi.PREFIX) == True and dpapi.PREFIX == "dpapi:v1:"
    assert dpapi.unprotect(dpapi.from_text(text)) == b"abc"


def test_from_text_rejects_missing_prefix():
    with pytest.raises(dpapi.DpapiError):
        dpapi.from_text("plain")
