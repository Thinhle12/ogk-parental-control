import base64
import os
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.models import AuditLog, Child, ChildRequest, Parent
from app.security import fieldcrypt
from app.security.fieldcrypt import FieldCryptError, decrypt_value, encrypt_value

PREFIX = "enc:v1:"


@pytest.fixture
def key():
    fieldcrypt.set_key(os.urandom(32))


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


def _db_bytes(settings) -> bytes:
    path = _db_path(settings)
    data = b""
    for p in (path, path.with_name(path.name + "-wal"), path.with_name(path.name + "-journal")):
        if p.exists():
            data += p.read_bytes()
    return data


def test_roundtrip(key):
    stored = encrypt_value("children.name", "Bé An")
    assert stored.startswith(PREFIX)
    assert "Bé An" not in stored
    assert decrypt_value("children.name", stored) == "Bé An"


def test_storage_format_is_nonce_ciphertext_tag(key):
    stored = encrypt_value("children.name", "abc")
    blob = base64.b64decode(stored.removeprefix(PREFIX), validate=True)
    assert len(blob) == 12 + len(b"abc") + 16


def test_nonce_random_two_ciphertexts_differ(key):
    a = encrypt_value("children.name", "same")
    b = encrypt_value("children.name", "same")
    assert a != b
    assert decrypt_value("children.name", a) == decrypt_value("children.name", b) == "same"


def test_tampered_ciphertext_fails(key):
    stored = encrypt_value("child_requests.message", "please more time")
    blob = bytearray(base64.b64decode(stored.removeprefix(PREFIX)))
    blob[15] ^= 0x01
    tampered = PREFIX + base64.b64encode(bytes(blob)).decode("ascii")
    with pytest.raises(FieldCryptError) as exc:
        decrypt_value("child_requests.message", tampered)
    assert "please" not in str(exc.value)


def test_malformed_ciphertext_fails(key):
    for bad in (PREFIX + "!!!not-base64", PREFIX + base64.b64encode(b"short").decode()):
        with pytest.raises(FieldCryptError):
            decrypt_value("children.name", bad)


def test_ciphertext_pasted_to_other_column_fails(key):
    stored = encrypt_value("children.name", "Bé An")
    with pytest.raises(FieldCryptError):
        decrypt_value("child_requests.message", stored)


def test_legacy_plaintext_read_as_is(key):
    assert decrypt_value("children.name", "Legacy Kid") == "Legacy Kid"
    assert decrypt_value("audit_logs.new_value_json", '{"a": 1}') == '{"a": 1}'


def test_set_key_rejects_wrong_length():
    with pytest.raises(FieldCryptError):
        fieldcrypt.set_key(b"x" * 16)


def test_birth_year_returns_int(client, db, parent_client):
    cid = parent_client.post("/children", json={"name": "Be An", "birth_year": 2013}).json()["id"]
    child = db.get(Child, cid)
    assert child.birth_year == 2013 and isinstance(child.birth_year, int)
    assert parent_client.get("/children").json()[0]["birth_year"] == 2013
    [(raw,)] = _raw(client.app.state.settings, "SELECT birth_year FROM children WHERE id = ?", cid)
    assert isinstance(raw, str) and raw.startswith(PREFIX)


def test_legacy_integer_birth_year_in_integer_column(settings, tmp_path):
    """A pre-SP3 database: children.birth_year is an INTEGER column with plain rows."""
    _raw(
        settings,
        "CREATE TABLE children (id INTEGER NOT NULL PRIMARY KEY, parent_id INTEGER NOT NULL "
        "REFERENCES parents (id) ON DELETE CASCADE, name VARCHAR(100) NOT NULL, "
        "birth_year INTEGER NOT NULL, created_at DATETIME NOT NULL)",
    )
    app = create_app(settings)
    try:
        with app.state.SessionLocal() as s:
            s.add(Parent(id=1, email="p@example.com", password_hash="x"))
            s.commit()
        _raw(settings, "INSERT INTO children (id, parent_id, name, birth_year, created_at) "
                       "VALUES (1, 1, 'Legacy Kid', 2012, '2026-01-01 00:00:00')")
        with app.state.SessionLocal() as s:
            legacy = s.get(Child, 1)
            assert legacy.name == "Legacy Kid"
            assert legacy.birth_year == 2012 and isinstance(legacy.birth_year, int)
            new = Child(parent_id=1, name="New Kid", birth_year=2014)
            s.add(new)
            s.commit()
            new_id = new.id
        assert _raw(settings, "SELECT typeof(birth_year) FROM children WHERE id = 1") == [("integer",)]
        [(name, by, by_type)] = _raw(
            settings, "SELECT name, birth_year, typeof(birth_year) FROM children WHERE id = ?", new_id
        )
        assert name.startswith(PREFIX) and by.startswith(PREFIX) and by_type == "text"
        with app.state.SessionLocal() as s:
            fresh = s.get(Child, new_id)
            assert fresh.name == "New Kid" and fresh.birth_year == 2014
    finally:
        app.state.engine.dispose()


def test_sqlite_file_has_no_plaintext(client, parent_client, device_client, db):
    cid = parent_client.post("/children", json={"name": "Be An", "birth_year": 2013}).json()["id"]
    code = parent_client.post("/enroll/pairing-codes", json={"child_id": cid}).json()["code"]
    claim = client.post("/enroll/claim", json={"code": code, "fingerprint": "fp-x", "device_name": "PC"})
    dev = device_client(claim.json()["access_token"])
    rid = dev.post("/requests", json={"type": "extend_time", "message": "xin them gio choi"}).json()["id"]
    r = parent_client.post(
        f"/requests/{rid}/resolve", json={"decision": "denied", "response_message": "khong duoc hom nay"}
    )
    assert r.status_code == 200
    # The API still returns plaintext.
    assert parent_client.get("/children").json()[0]["name"] == "Be An"
    req = db.get(ChildRequest, rid)
    assert req.message == "xin them gio choi" and req.response_message == "khong duoc hom nay"
    audits = db.query(AuditLog).all()
    assert any(a.new_value_json and "Be An" in a.new_value_json for a in audits)

    settings = client.app.state.settings
    db.close()
    client.app.state.engine.dispose()
    data = _db_bytes(settings)
    assert len(data) > 0
    for secret in (
        b"Be An",
        b"xin them gio choi",
        b"khong duoc hom nay",
        b'"birth_year": 2013',
        b'"response_message": ',
    ):
        assert secret not in data, secret
    assert PREFIX.encode() in data


def test_no_hardcoded_key(settings, tmp_path):
    s1 = settings
    s2 = settings.model_copy(update={
        "database_url": f"sqlite:///{tmp_path / 'other.db'}",
        "data_key_b64": base64.b64encode(os.urandom(32)).decode("ascii"),
    })
    assert s1.data_key_b64 != s2.data_key_b64
    app1 = create_app(s1)
    try:
        with TestClient(app1) as c:
            with app1.state.SessionLocal() as s:
                p = Parent(email="k@example.com", password_hash="x")
                s.add(p)
                s.flush()
                s.add(Child(parent_id=p.id, name="Key Kid", birth_year=2015))
                s.commit()
            assert c.get("/health").status_code == 200
        [(stored,)] = _raw(s1, "SELECT name FROM children")
        assert decrypt_value("children.name", stored) == "Key Kid"
    finally:
        app1.state.engine.dispose()
    app2 = create_app(s2)
    try:
        with pytest.raises(FieldCryptError):
            decrypt_value("children.name", stored)
    finally:
        app2.state.engine.dispose()


def test_create_app_fails_clearly_on_unreadable_data_key(settings, tmp_path):
    from app.security.keyfile import KeyUnreadable

    path = tmp_path / "data_key.b64"
    path.write_text("garbage-not-a-key")
    s = settings.model_copy(update={"data_key_b64": None, "data_key_file": str(path)})
    with pytest.raises(KeyUnreadable, match="data encryption key"):
        create_app(s)
    assert path.read_text() == "garbage-not-a-key"


def _seed_encrypted_child(settings):
    app = create_app(settings)
    try:
        with app.state.SessionLocal() as s:
            p = Parent(email="seed@example.com", password_hash="x")
            s.add(p)
            s.flush()
            s.add(Child(parent_id=p.id, name="Seed Kid", birth_year=2015))
            s.commit()
    finally:
        app.state.engine.dispose()


@pytest.mark.parametrize("column", [
    ("children", "name"), ("children", "birth_year"),
    ("child_requests", "message"), ("child_requests", "response_message"),
    ("audit_logs", "old_value_json"), ("audit_logs", "new_value_json"),
])
def test_create_app_refuses_new_data_key_when_db_holds_encrypted_data(settings, tmp_path, column):
    """I2(a): a lost key file must never be silently replaced while enc:v1: rows exist."""
    from app.security.keyfile import KeyUnreadable

    create_app(settings).state.engine.dispose()  # schema only
    table, col = column
    conn = sqlite3.connect(_db_path(settings))
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        if table == "children":
            conn.execute(f"INSERT INTO children (id, parent_id, name, birth_year, created_at)"
                         f" VALUES (1, 1, 'x', 2015, '2026-12-07')")
            conn.execute(f"UPDATE children SET {col}='enc:v1:AAAA'")
        else:
            cols = [r[1] for r in conn.execute(f"PRAGMA table_info({table})")
                    if r[3] and r[4] is None and r[1] != "id"]
            names = ["id", *cols] + ([col] if col not in cols else [])
            values = [1] + ["2026-12-07" if "_at" in c else ("enc:v1:AAAA" if c == col else "x")
                            for c in names[1:]]
            conn.execute(f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
                         values)
        conn.commit()
    finally:
        conn.close()
    key_path = tmp_path / "lost" / "data_key.b64"
    s = settings.model_copy(update={"data_key_b64": None, "data_key_file": str(key_path)})
    with pytest.raises(KeyUnreadable, match="data key missing but database holds encrypted data"):
        create_app(s)
    assert not key_path.exists()
    _db_path(settings).unlink()  # engine disposed: no open handle keeps the file locked


def test_create_app_refuses_new_data_key_after_real_use(settings, tmp_path):
    from app.security.keyfile import KeyUnreadable

    _seed_encrypted_child(settings)
    key_path = tmp_path / "data_key.b64"
    s = settings.model_copy(update={"data_key_b64": None, "data_key_file": str(key_path)})
    with pytest.raises(KeyUnreadable, match="restore the key file or set OGK_DATA_KEY_B64"):
        create_app(s)
    assert not key_path.exists()


def test_create_app_generates_data_key_for_empty_or_plaintext_db(settings, tmp_path):
    key_path = tmp_path / "data_key.b64"
    s = settings.model_copy(update={"data_key_b64": None, "data_key_file": str(key_path)})
    create_app(s).state.engine.dispose()  # empty DB: a new key is fine
    assert key_path.exists()
    key_path.unlink()
    conn = sqlite3.connect(_db_path(settings))
    try:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("INSERT INTO children (id, parent_id, name, birth_year, created_at)"
                     " VALUES (1, 1, 'Legacy Kid', 2014, '2026-12-07')")
        conn.commit()
    finally:
        conn.close()
    create_app(s).state.engine.dispose()  # legacy plaintext DB: a new key is fine
    assert key_path.exists()
