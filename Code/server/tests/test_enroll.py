from datetime import timedelta

import pytest
from fastapi import Depends

from app.models import AuditLog, Child, Device, PairingCode
from app.security.rbac import require_device, require_reader
from app.services import enrollment_service


def _code(parent_client, child_id=None) -> str:
    body = {"child_id": child_id} if child_id is not None else {}
    r = parent_client.post("/enroll/pairing-codes", json=body)
    assert r.status_code == 201
    return r.json()["code"]


def _claim(client, code, **over):
    body = {"code": code, "fingerprint": "fp-1", "device_name": "PC", **over}
    return client.post("/enroll/claim", json=body)


def test_claim_with_existing_child(parent_client, client, child, db):
    r = _claim(client, _code(parent_client, child))
    assert r.status_code == 201
    body = r.json()
    assert body["child_id"] == child
    assert body["access_token"] and body["refresh_token"] and body["access_expires_at"]
    dev = db.get(Device, body["device_id"])
    assert dev.child_id == child
    assert len(dev.fingerprint_hash) == 64 and dev.fingerprint_hash != "fp-1"
    log = db.query(AuditLog).filter_by(action="device.enroll").one()
    assert log.actor_type == "parent" and log.child_id == child and log.target_id == dev.id


def test_claim_creates_child_when_code_has_none(parent_client, client, db):
    r = _claim(client, _code(parent_client), child_name="Mai", birth_year=2014)
    assert r.status_code == 201
    child = db.get(Child, r.json()["child_id"])
    assert (child.name, child.birth_year) == ("Mai", 2014)
    assert [c["name"] for c in parent_client.get("/children").json()] == ["Mai"]


def test_claim_without_child_info_rejected(parent_client, client, db):
    code = _code(parent_client)
    r = _claim(client, code)
    assert r.status_code == 422
    assert r.json()["error_code"] == "CHILD_INFO_REQUIRED"
    assert _claim(client, code, child_name="Mai", birth_year=2014).status_code == 201  # not burned


def test_unknown_code_404(client):
    r = _claim(client, "ABCDEFGH")
    assert r.status_code == 404
    assert r.json()["error_code"] == "PAIRING_CODE_INVALID"


def test_code_used_twice_rejected(parent_client, client, child):
    code = _code(parent_client, child)
    assert _claim(client, code).status_code == 201
    r = _claim(client, code)
    assert r.status_code == 409
    assert r.json()["error_code"] == "PAIRING_CODE_USED"


def test_code_expires_after_10_min(parent_client, client, child, frozen_now):
    code = _code(parent_client, child)
    frozen_now.advance(minutes=10, seconds=1)
    r = _claim(client, code)
    assert r.status_code == 410
    assert r.json()["error_code"] == "PAIRING_CODE_EXPIRED"


def test_code_valid_just_before_expiry(parent_client, client, child, frozen_now):
    code = _code(parent_client, child)
    frozen_now.advance(minutes=9, seconds=59)
    assert _claim(client, code).status_code == 201


def test_code_normalized(parent_client, client, child):
    code = _code(parent_client, child)
    messy = " " + code.lower()[:4] + "-" + code.lower()[4:] + " "
    assert _claim(client, messy).status_code == 201


def test_code_alphabet_unambiguous(db, parent_client, child):
    from app.models import Parent

    parent = db.query(Parent).one()
    codes = [enrollment_service.create_pairing_code(db, parent.id, None, None).code for _ in range(200)]
    assert len(set(codes)) == 200
    for c in codes:
        assert len(c) == 8
        assert not set(c) & set("0O1I")


def test_code_generation_retries_on_collision(db, parent_client, monkeypatch):
    from app.models import Parent

    parent = db.query(Parent).one()
    first = enrollment_service.create_pairing_code(db, parent.id, None, None).code
    seq = iter([first, first, "ZZZZZZZZ"])
    monkeypatch.setattr(enrollment_service, "_generate_code", lambda: next(seq))
    assert enrollment_service.create_pairing_code(db, parent.id, None, None).code == "ZZZZZZZZ"


def test_pairing_code_for_foreign_child_404(parent_client_b, child_of_a):
    r = parent_client_b.post("/enroll/pairing-codes", json={"child_id": child_of_a})
    assert r.status_code == 404


def test_pairing_code_requires_auth_and_csrf(client, parent_client):
    assert client.post("/enroll/pairing-codes", json={}).status_code == 401
    del parent_client.headers["X-CSRF-Token"]
    assert parent_client.post("/enroll/pairing-codes", json={}).status_code == 403


def test_pairing_code_expiry_returned(parent_client, frozen_now):
    r = parent_client.post("/enroll/pairing-codes", json={})
    assert r.json()["expires_at"] == "2026-01-01T12:10:00Z"


def test_refresh_reuse_rejected_new_pair_works(client, enrolled_device):
    _, access, refresh = enrolled_device
    r = client.post("/enroll/refresh", json={"refresh_token": refresh})
    assert r.status_code == 200
    new = r.json()
    assert new["access_token"] != access and new["refresh_token"] != refresh and new["access_expires_at"]
    again = client.post("/enroll/refresh", json={"refresh_token": refresh})
    assert again.status_code == 401
    assert again.json()["error_code"] == "TOKEN_INVALID"
    assert client.post("/enroll/refresh", json={"refresh_token": new["refresh_token"]}).status_code == 200


def _add_probe_routes(app):
    @app.get("/_me")
    def _me(device=Depends(require_device)):
        return {"device_id": device.id}

    @app.get("/_read/{child_id}")
    def _read(cid: int = Depends(require_reader)):
        return {"child_id": cid}


def test_require_device_missing_or_bad_header(client, enrolled_device):
    _add_probe_routes(client.app)
    assert client.get("/_me").status_code == 401
    assert client.get("/_me").json()["error_code"] == "NOT_AUTHENTICATED"
    assert client.get("/_me", headers={"Authorization": "Basic abc"}).status_code == 401
    r = client.get("/_me", headers={"Authorization": "Bearer nope"})
    assert (r.status_code, r.json()["error_code"]) == (401, "TOKEN_INVALID")


def test_revoked_device_access_token_rejected_immediately(client, parent_client, enrolled_device, device_client):
    _add_probe_routes(client.app)
    device_id, access, refresh = enrolled_device
    dc = device_client(access)
    assert dc.get("/_me").json() == {"device_id": device_id}
    assert parent_client.post(f"/devices/{device_id}/revoke").status_code == 204
    r = dc.get("/_me")
    assert (r.status_code, r.json()["error_code"]) == (401, "DEVICE_REVOKED")
    assert client.post("/enroll/refresh", json={"refresh_token": refresh}).status_code == 401


def test_revoke_writes_audit(parent_client, enrolled_device, db):
    device_id = enrolled_device[0]
    parent_client.post(f"/devices/{device_id}/revoke")
    log = db.query(AuditLog).filter_by(action="device.revoke").one()
    assert log.target_id == device_id and log.actor_type == "parent"


def test_other_parent_cannot_revoke(parent_client_b, enrolled_device, db):
    r = parent_client_b.post(f"/devices/{enrolled_device[0]}/revoke")
    assert r.status_code == 404
    assert db.get(Device, enrolled_device[0]).revoked_at is None


def test_revoke_unknown_device_404(parent_client):
    assert parent_client.post("/devices/9999/revoke").status_code == 404


def test_require_reader_parent_device_and_others(
    client, parent_client, parent_client_b, enrolled_device, device_client, child
):
    _add_probe_routes(client.app)
    _, access, _ = enrolled_device
    assert parent_client.get(f"/_read/{child}").json() == {"child_id": child}
    assert device_client(access).get(f"/_read/{child}").json() == {"child_id": child}
    assert device_client(access).get(f"/_read/{child + 100}").status_code == 404
    assert parent_client_b.get(f"/_read/{child}").status_code == 404
    assert client.get(f"/_read/{child}").status_code == 401


def test_claim_creating_child_writes_child_create_audit(parent_client, client, db):
    r = _claim(client, _code(parent_client), child_name="Mai", birth_year=2014)
    log = db.query(AuditLog).filter_by(action="child.create").one()
    assert log.target_id == r.json()["child_id"] and log.actor_type == "parent"


def test_claim_future_birth_year_rejected(parent_client, client):
    r = _claim(client, _code(parent_client), child_name="Mai", birth_year=2099)
    assert r.status_code == 422


def test_claim_failure_issuing_tokens_leaves_code_unburned(parent_client, client, db, monkeypatch):
    from app.services import enrollment_service as es

    code = _code(parent_client)

    def boom(*a, **k):
        raise RuntimeError("x")

    monkeypatch.setattr(es, "issue_device_tokens", boom)
    assert _claim(client, code, child_name="Mai", birth_year=2014).status_code == 500
    monkeypatch.undo()
    assert db.query(PairingCode).filter_by(code=code).one().used_at is None
    assert db.query(Device).count() == 0


def test_reader_ignores_non_bearer_authorization(client, parent_client, child):
    _add_probe_routes(client.app)
    r = parent_client.get(f"/_read/{child}", headers={"Authorization": "Basic x"})
    assert r.status_code == 200


def test_response_datetimes_are_explicit_utc(parent_client, enrolled_device, child, frozen_now):
    device_id, access, _ = enrolled_device
    from fastapi.testclient import TestClient

    assert parent_client.post("/commands", json={"device_id": device_id, "type": "lock_now"}).status_code == 201
    d = TestClient(parent_client.app, base_url="https://testserver", raise_server_exceptions=False)
    d.headers["Authorization"] = f"Bearer {access}"
    hb = d.post("/heartbeat", json={"quota_used_today_sec": 0, "status": "ok"}).json()
    assert hb["pending_commands"][0]["created_at"] == "2026-01-01T12:00:00Z"
    assert d.post("/requests", json={"type": "extend_time", "message": "x"}).status_code == 201
    reqs = parent_client.get(f"/requests?child_id={child}").json()
    assert reqs[0]["created_at"].endswith("Z") and reqs[0]["resolved_at"] is None
    audit = parent_client.get(f"/audit?child_id={child}").json()
    assert audit["items"][0]["created_at"].endswith("Z")
    summary = parent_client.get(f"/reports/summary?child_id={child}").json()
    assert all(r["created_at"].endswith("Z") for r in summary["recent_requests"]) and summary["recent_requests"]


def test_claim_returns_server_public_key(parent_client, client, child):
    from app.security.signing import public_key_b64

    r = _claim(client, _code(parent_client, child))
    assert r.status_code == 201
    assert r.json()["server_public_key"] == public_key_b64(client.app.state.private_key)
