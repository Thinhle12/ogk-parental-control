from datetime import datetime, timedelta

import base64
import os

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app import clock
from app.config import Settings
from app.main import create_app


@pytest.fixture
def settings(tmp_path):
    raw = Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    return Settings(
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        signing_key_b64=base64.b64encode(raw).decode("ascii"),
        # Random per test: no fixed data key exists anywhere in the code or tests.
        data_key_b64=base64.b64encode(os.urandom(32)).decode("ascii"),
        login_rate_limit=1000,
    )


@pytest.fixture
def client(settings):
    test_client = TestClient(create_app(settings), base_url="https://testserver", raise_server_exceptions=False)
    yield test_client
    test_client.app.state.engine.dispose()


@pytest.fixture
def db(client):
    session = client.app.state.SessionLocal()
    try:
        yield session
    finally:
        session.close()


class FrozenNow:
    def __init__(self, value: datetime):
        self.value = value

    def set(self, value: datetime) -> None:
        self.value = value

    def advance(self, **kwargs) -> None:
        self.value += timedelta(**kwargs)


@pytest.fixture
def frozen_now(monkeypatch):
    frozen = FrozenNow(datetime(2026, 1, 1, 12, 0, 0))
    monkeypatch.setattr(clock, "utcnow", lambda: frozen.value)
    return frozen


@pytest.fixture
def device(db):
    from app.models import Child, Device, Parent

    parent = Parent(email="p@example.com", password_hash="x")
    child = Child(name="Kid", birth_year=2015, parent=parent)
    dev = Device(name="PC", fingerprint_hash="f" * 64, child=child)
    db.add_all([parent, child, dev])
    db.commit()
    return dev


PARENT_PASSWORD = "correct-horse-battery"


@pytest.fixture
def make_parent_client(client, request):
    """Factory: register + login a parent on the shared app; returns a TestClient with its own cookie jar
    and the X-CSRF-Token header preset. Extra clients never dispose the engine."""

    def _make(email: str = "parent@example.com") -> TestClient:
        if "frozen_now" in request.fixturenames:
            request.getfixturevalue("frozen_now")
        c = TestClient(client.app, base_url="https://testserver", raise_server_exceptions=False)
        assert c.post("/auth/register", json={"email": email, "password": PARENT_PASSWORD}).status_code == 201
        assert c.post("/auth/login", json={"email": email, "password": PARENT_PASSWORD}).status_code == 200
        c.headers["X-CSRF-Token"] = c.cookies.get("csrf_token")
        return c

    return _make


@pytest.fixture
def parent_client(make_parent_client):
    return make_parent_client()


@pytest.fixture
def parent_client_b(make_parent_client):
    return make_parent_client("parent-b@example.com")


@pytest.fixture
def child(parent_client, client):
    """A child with no policy yet. Creating a child also stores the age-default policy; it is
    removed here so the many tests that start from "no policy" keep their meaning. The age
    default itself is covered in test_children.py."""
    from app.models import AuditLog, Policy

    r = parent_client.post("/children", json={"name": "Bin", "birth_year": 2015})
    assert r.status_code == 201
    child_id = r.json()["id"]
    with client.app.state.SessionLocal() as session:
        session.query(Policy).filter_by(child_id=child_id).delete()
        session.query(AuditLog).filter_by(child_id=child_id, action="policy.update").delete()
        session.commit()
    return child_id


@pytest.fixture
def child_of_a(child):
    return child


@pytest.fixture
def device_client(client):
    """Factory: TestClient carrying `Authorization: Bearer <access>` on the shared app."""

    def _make(access: str) -> TestClient:
        c = TestClient(client.app, base_url="https://testserver", raise_server_exceptions=False)
        c.headers["Authorization"] = f"Bearer {access}"
        return c

    return _make


@pytest.fixture
def enrolled_device(parent_client, client, child):
    """Pairs a device to `child`; returns (device_id, access_token, refresh_token)."""
    code = parent_client.post("/enroll/pairing-codes", json={"child_id": child}).json()["code"]
    r = client.post("/enroll/claim", json={"code": code, "fingerprint": "fp-1", "device_name": "PC"})
    assert r.status_code == 201
    body = r.json()
    return body["device_id"], body["access_token"], body["refresh_token"]
