import datetime
import hashlib
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.models import Child
from app.security import fieldcrypt
from app.tools import cert_fingerprint, encrypt_existing

PREFIX = "enc:v1:"
SERVER_DIR = Path(__file__).resolve().parents[1]
ENCRYPTED = {
    "children": ("name", "birth_year"),
    "child_requests": ("message", "response_message"),
    "audit_logs": ("old_value_json", "new_value_json"),
}


def _db_path(settings) -> Path:
    return Path(settings.database_url.removeprefix("sqlite:///"))


def _raw(settings, sql, *params):
    conn = sqlite3.connect(_db_path(settings))
    try:
        rows = conn.execute(sql, params).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


def _snapshot(settings) -> dict:
    out = {}
    for table, cols in ENCRYPTED.items():
        out[table] = _raw(settings, f"SELECT id, {', '.join(cols)} FROM {table} ORDER BY id")
    return out


@pytest.fixture
def legacy_db(client, device, db):
    """App DB with ORM (encrypted) rows plus one plaintext row per encrypted table, as a pre-SP3 DB had."""
    settings = client.app.state.settings
    device_id, child_id, parent_id = device.id, device.child_id, device.child.parent_id
    db.close()
    client.app.state.engine.dispose()
    _raw(settings, "INSERT INTO children (id, parent_id, name, birth_year, created_at) "
                   "VALUES (100, ?, 'Legacy Kid', 2012, '2026-01-01 00:00:00')", parent_id)
    _raw(settings, "INSERT INTO child_requests (id, child_id, device_id, type, message, status, created_at, "
                   "response_message) VALUES (100, ?, ?, 'extend_time', 'old please', 'denied', "
                   "'2026-01-01 00:00:00', 'old no')", child_id, device_id)
    _raw(settings, "INSERT INTO audit_logs (id, actor_type, action, child_id, old_value_json, new_value_json, "
                   "created_at) VALUES (100, 'parent', 'child.create', ?, NULL, '{\"name\": \"Legacy Kid\"}', "
                   "'2026-01-01 00:00:00')", child_id)
    return settings


def test_encrypt_existing_converts_legacy_rows_and_is_idempotent(legacy_db, capsys):
    settings = legacy_db
    before = _snapshot(settings)
    already = before["children"][0]
    assert already[1].startswith(PREFIX)

    assert encrypt_existing.main([], settings=settings) == 0
    assert capsys.readouterr().out.split()[0] == "3"

    after = _snapshot(settings)
    for table, rows in after.items():
        for row in rows:
            for value in row[1:]:
                assert value is None or (isinstance(value, str) and value.startswith(PREFIX)), (table, row)
    assert after["children"][0] == already  # rows already encrypted are left untouched
    path = _db_path(settings)
    data = b"".join(
        p.read_bytes() for p in (path, path.with_name(path.name + "-wal")) if p.exists()
    )
    for secret in (b"Legacy Kid", b"old please", b"old no"):
        assert secret not in data

    fieldcrypt.set_key(fieldcrypt.load_data_key(settings))
    [(name, by)] = _raw(settings, "SELECT name, birth_year FROM children WHERE id = 100")
    assert fieldcrypt.decrypt_value("children.name", name) == "Legacy Kid"
    assert fieldcrypt.decrypt_value("children.birth_year", by) == "2012"
    [(new_json,)] = _raw(settings, "SELECT new_value_json FROM audit_logs WHERE id = 100")
    assert fieldcrypt.decrypt_value("audit_logs.new_value_json", new_json) == '{"name": "Legacy Kid"}'

    assert encrypt_existing.main([], settings=settings) == 0
    assert capsys.readouterr().out.split()[0] == "0"
    assert _snapshot(settings) == after


def test_encrypted_legacy_rows_read_back_through_orm(legacy_db):
    from app.main import create_app

    assert encrypt_existing.main([], settings=legacy_db) == 0
    app = create_app(legacy_db)
    try:
        with app.state.SessionLocal() as s:
            kid = s.get(Child, 100)
            assert kid.name == "Legacy Kid" and kid.birth_year == 2012
    finally:
        app.state.engine.dispose()


def test_encrypt_existing_is_atomic(legacy_db, monkeypatch, capsys):
    settings = legacy_db
    before = _snapshot(settings)
    real = fieldcrypt.encrypt_value
    calls = {"n": 0}

    def flaky(label, plaintext):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("boom")
        return real(label, plaintext)

    monkeypatch.setattr(fieldcrypt, "encrypt_value", flaky)
    with pytest.raises(RuntimeError):
        encrypt_existing.main([], settings=settings)
    assert calls["n"] == 3
    assert _snapshot(settings) == before


def test_encrypt_existing_refuses_wrong_key(legacy_db, capsys):
    import base64
    import os

    settings = legacy_db
    before = _snapshot(settings)
    wrong = settings.model_copy(update={"data_key_b64": base64.b64encode(os.urandom(32)).decode("ascii")})
    assert encrypt_existing.main([], settings=wrong) == 1
    assert "key" in capsys.readouterr().err.lower()
    assert _snapshot(settings) == before


def test_encrypt_existing_never_creates_a_key(legacy_db, tmp_path, capsys):
    settings = legacy_db.model_copy(
        update={"data_key_b64": None, "data_key_file": str(tmp_path / "missing" / "data_key.b64")}
    )
    before = _snapshot(settings)
    assert encrypt_existing.main([], settings=settings) == 2
    assert not (tmp_path / "missing" / "data_key.b64").exists()
    assert _snapshot(settings) == before


def _make_cert(path: Path) -> bytes:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now)
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("localhost")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert.public_bytes(serialization.Encoding.DER)


def test_cert_fingerprint_matches_known_cert(tmp_path, capsys):
    pem = tmp_path / "server.pem"
    der = _make_cert(pem)
    expected = hashlib.sha256(der).hexdigest()
    assert cert_fingerprint.main([str(pem)]) == 0
    assert capsys.readouterr().out.strip() == expected


def test_cert_fingerprint_runs_as_module(tmp_path):
    pem = tmp_path / "server.pem"
    der = _make_cert(pem)
    out = subprocess.run(
        [sys.executable, "-m", "app.tools.cert_fingerprint", str(pem)],
        cwd=SERVER_DIR, capture_output=True, text=True, timeout=60,
    )
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == hashlib.sha256(der).hexdigest()


def test_cert_fingerprint_rejects_bad_input(tmp_path, capsys):
    bad = tmp_path / "bad.pem"
    bad.write_text("not a certificate")
    assert cert_fingerprint.main([str(bad)]) == 2
    assert cert_fingerprint.main([str(tmp_path / "missing.pem")]) == 2
    assert cert_fingerprint.main([]) == 2


def _file_keyed(settings, tmp_path):
    """Settings whose keys live only in (auto-generated) key files, as on a default install."""
    from app.main import create_app

    s = settings.model_copy(update={
        "data_key_b64": None, "data_key_file": str(tmp_path / "keys" / "data_key.b64"),
        "signing_key_b64": None, "signing_key_file": str(tmp_path / "keys" / "signing_key.b64"),
    })
    create_app(s).state.engine.dispose()  # generates both key files
    return s


def _exported(out: str) -> dict[str, str]:
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def test_export_key_prints_labelled_keys_that_restore_the_server(settings, tmp_path, capsys):
    """I2(b): an auto-generated (DPAPI-protected) key can be backed up as OGK_*_KEY_B64."""
    import base64

    from app.security.keyfile import load_or_create_key
    from app.tools import export_key

    s = _file_keyed(settings, tmp_path)
    capsys.readouterr()
    assert export_key.main(["--data"], settings=s) == 0
    cap = capsys.readouterr()
    got = _exported(cap.out)
    assert list(got) == ["OGK_DATA_KEY_B64"]
    assert "secret" in cap.err.lower()
    data = load_or_create_key(None, Path(s.data_key_file), 32, label="x")
    assert base64.b64decode(got["OGK_DATA_KEY_B64"]) == data

    assert export_key.main(["--signing"], settings=s) == 0
    got = _exported(capsys.readouterr().out)
    assert list(got) == ["OGK_SIGNING_KEY_B64"]
    signing = load_or_create_key(None, Path(s.signing_key_file), 32, label="x")
    assert base64.b64decode(got["OGK_SIGNING_KEY_B64"]) == signing

    assert export_key.main(["--data", "--signing"], settings=s) == 0
    assert list(_exported(capsys.readouterr().out)) == ["OGK_DATA_KEY_B64", "OGK_SIGNING_KEY_B64"]


def test_export_key_requires_an_explicit_flag(settings, tmp_path, capsys):
    from app.tools import export_key

    s = _file_keyed(settings, tmp_path)
    capsys.readouterr()
    assert export_key.main([], settings=s) == 2
    assert export_key.main(["--bogus"], settings=s) == 2
    assert capsys.readouterr().out == ""


def test_export_key_never_creates_a_key(settings, tmp_path, capsys):
    from app.tools import export_key

    s = settings.model_copy(update={
        "data_key_b64": None, "data_key_file": str(tmp_path / "none" / "data_key.b64"),
        "signing_key_b64": None, "signing_key_file": str(tmp_path / "none" / "signing_key.b64"),
    })
    assert export_key.main(["--data"], settings=s) == 2
    assert export_key.main(["--signing"], settings=s) == 2
    assert capsys.readouterr().out == ""
    assert not (tmp_path / "none").exists()


def test_export_key_runs_as_module():
    out = subprocess.run(
        [sys.executable, "-m", "app.tools.export_key"],
        cwd=SERVER_DIR, capture_output=True, text=True, timeout=60,
    )
    assert out.returncode == 2  # no flag: usage only, nothing printed to stdout
    assert out.stdout == ""
    assert "--data" in out.stderr
