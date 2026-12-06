from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app import clock
from app.config import Settings
from app.main import create_app


@pytest.fixture
def settings(tmp_path):
    return Settings(database_url=f"sqlite:///{tmp_path / 'test.db'}", signing_key_b64=None)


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
