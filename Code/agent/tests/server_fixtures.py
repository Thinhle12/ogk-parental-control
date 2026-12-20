"""Pytest plugin: an in-process OGK server plus a parent helper to drive it."""
from __future__ import annotations

import base64
import os

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.security.signing import public_key_b64
from ogk_shared.policy_schema import PolicyRules

PARENT_PASSWORD = "correct-horse-battery"


def default_rules(**over) -> PolicyRules:
    """All slots allowed, quota 60/120, fail_open after 3 days."""
    data = {
        "daily_quota": {"weekday_minutes": 60, "weekend_minutes": 120},
        "weekly_schedule": [[True] * 48 for _ in range(7)],
        "app_rules": [],
        "domain_rules": [],
        "safe_search_enforced": True,
        "offline_fallback": "fail_open",
        "offline_fallback_after_days": 3,
    }
    data.update(over)
    return PolicyRules.model_validate(data)


class ParentHelper:
    def __init__(self, app):
        self.client = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
        email = "parent@example.com"
        assert self.client.post(
            "/auth/register", json={"email": email, "password": PARENT_PASSWORD}
        ).status_code == 201
        assert self.client.post(
            "/auth/login", json={"email": email, "password": PARENT_PASSWORD}
        ).status_code == 200
        self.client.headers["X-CSRF-Token"] = self.client.cookies.get("csrf_token")
        r = self.client.post("/children", json={"name": "Bin", "birth_year": 2015})
        assert r.status_code == 201
        self.child_id = r.json()["id"]
        # A new child gets the age-default policy; these tests start from "no policy yet".
        from app.models import AuditLog, Policy

        with app.state.SessionLocal() as session:
            session.query(Policy).filter_by(child_id=self.child_id).delete()
            session.query(AuditLog).filter_by(child_id=self.child_id, action="policy.update").delete()
            session.commit()

    def new_pairing_code(self) -> str:
        r = self.client.post("/enroll/pairing-codes", json={"child_id": self.child_id})
        assert r.status_code == 201
        return r.json()["code"]

    def post_policy(self, rules) -> dict:
        if isinstance(rules, PolicyRules):
            rules = rules.model_dump(mode="json")
        r = self.client.post("/policy", json={"child_id": self.child_id, "rules": rules})
        assert r.status_code == 201, r.text
        return r.json()

    def revoke(self, device_id: int) -> None:
        assert self.client.post(f"/devices/{device_id}/revoke").status_code == 204

    def command(self, device_id: int, type_: str, payload: dict | None = None) -> int:
        body = {"device_id": device_id, "type": type_}
        if payload is not None:
            body["payload"] = payload
        r = self.client.post("/commands", json=body)
        assert r.status_code == 201
        return r.json()["id"]


@pytest.fixture
def server(tmp_path):
    raw = Ed25519PrivateKey.generate().private_bytes(
        serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption()
    )
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'server.db'}",
        signing_key_b64=base64.b64encode(raw).decode("ascii"),
        # Never let create_app generate a data key file in the working directory.
        data_key_b64=base64.b64encode(os.urandom(32)).decode("ascii"),
        data_key_file=str(tmp_path / "data_key.b64"),
        login_rate_limit=1000,
    )
    c = TestClient(create_app(settings), base_url="https://testserver", raise_server_exceptions=False)
    c.server_pubkey = public_key_b64(c.app.state.private_key)
    yield c
    c.app.state.engine.dispose()


@pytest.fixture
def parent(server):
    return ParentHelper(server.app)


@pytest.fixture
def pairing_code(parent):
    return parent.new_pairing_code()


@pytest.fixture
def post_policy(parent):
    return parent.post_policy
