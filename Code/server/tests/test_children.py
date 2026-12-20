from app.models import AuditLog


def test_create_and_list_children_writes_audit(parent_client, db):
    r = parent_client.post("/children", json={"name": "Bin", "birth_year": 2015})
    assert r.status_code == 201
    body = r.json()
    assert body["name"] == "Bin" and body["birth_year"] == 2015
    lst = parent_client.get("/children")
    assert [c["id"] for c in lst.json()] == [body["id"]]
    logs = db.query(AuditLog).filter_by(action="child.create").all()
    assert len(logs) == 1
    assert logs[0].ip_address is not None
    assert logs[0].child_id == body["id"]
    assert logs[0].actor_type == "parent"


def test_children_isolated_between_parents(make_parent_client):
    a, b = make_parent_client("a@x.com"), make_parent_client("b@x.com")
    a.post("/children", json={"name": "Bin", "birth_year": 2015})
    assert b.get("/children").json() == []


def test_get_owned_child_other_parent_is_404(make_parent_client, db):
    import pytest

    from app.errors import DomainError
    from app.models import Parent
    from app.services import child_service

    a, b = make_parent_client("a@x.com"), make_parent_client("b@x.com")
    cid = a.post("/children", json={"name": "Bin", "birth_year": 2015}).json()["id"]
    b_id = db.query(Parent).filter_by(email="b@x.com").one().id
    with pytest.raises(DomainError) as e:
        child_service.get_owned_child(db, b_id, cid)
    assert e.value.status == 404 and e.value.error_code == "NOT_FOUND"


def test_birth_year_validation(parent_client):
    for year in (1999, 2999):
        assert parent_client.post("/children", json={"name": "K", "birth_year": year}).status_code == 422
    assert parent_client.post("/children", json={"name": "", "birth_year": 2015}).status_code == 422


def test_list_child_devices(parent_client, enrolled_device, child):
    device_id = enrolled_device[0]
    r = parent_client.get(f"/children/{child}/devices")
    assert r.status_code == 200
    body = r.json()
    assert [d["id"] for d in body] == [device_id]
    assert set(body[0]) == {"id", "name", "enrolled_at", "last_seen_at", "revoked_at"}
    assert body[0]["name"] == "PC" and body[0]["enrolled_at"].endswith("Z") and body[0]["revoked_at"] is None
    parent_client.post(f"/devices/{device_id}/revoke")
    assert parent_client.get(f"/children/{child}/devices").json()[0]["revoked_at"].endswith("Z")


def test_new_child_starts_with_the_age_default_policy(parent_client):
    import json
    from datetime import datetime, timezone

    this_year = datetime.now(timezone.utc).year
    young = parent_client.post("/children", json={"name": "Bin", "birth_year": this_year - 9}).json()["id"]
    teen = parent_client.post("/children", json={"name": "Bon", "birth_year": this_year - 14}).json()["id"]
    for child_id, quota, groups in ((young, 60, {"restricted", "social", "game"}), (teen, 120, {"restricted", "social"})):
        history = parent_client.get(f"/policy/history?child_id={child_id}").json()
        assert [h["version"] for h in history] == [1]
        rules = json.loads(history[0]["rules_json"])
        assert rules["daily_quota"]["weekday_minutes"] == quota and set(rules["blocked_categories"]) == groups


def test_pairing_a_new_child_creates_the_default_policy_once(parent_client, client):
    import json

    code = parent_client.post("/enroll/pairing-codes", json={}).json()["code"]
    r = client.post("/enroll/claim", json={"code": code, "fingerprint": "fp-new", "device_name": "PC",
                                           "child_name": "Mai", "birth_year": 2016})
    assert r.status_code == 201
    child_id = r.json()["child_id"]
    history = parent_client.get(f"/policy/history?child_id={child_id}").json()
    assert [h["version"] for h in history] == [1]
    assert json.loads(history[0]["rules_json"])["daily_quota"]["weekday_minutes"] == 60
