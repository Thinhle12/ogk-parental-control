import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.main import create_app
from app.models import AuditLog, Event
from tests.test_events import ev, post
from tests.test_heartbeat import hb
from tests.test_policy import make_rules, post_policy


@pytest.fixture
def dev(enrolled_device, device_client):
    return device_client(enrolled_device[1])


def test_audit_lists_policy_change_with_old_new(parent_client, child):
    post_policy(parent_client, child, make_rules(weekday=60))
    post_policy(parent_client, child, make_rules(weekday=90))
    r = parent_client.get("/audit", params={"child_id": child, "target_type": "policy"})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 2
    newest = body["items"][0]
    assert set(newest) == {
        "actor_type", "actor_id", "action", "target_type", "target_id",
        "old_value", "new_value", "ip_address", "created_at",
    }
    assert isinstance(newest["new_value"], dict) and isinstance(newest["old_value"], dict)
    assert body["items"][1]["old_value"] is None


def test_audit_pagination(parent_client, child):
    for w in (30, 40, 50, 60):
        post_policy(parent_client, child, make_rules(weekday=w))
    total = parent_client.get("/audit", params={"child_id": child}).json()["total"]
    r = parent_client.get("/audit", params={"child_id": child, "limit": 2, "offset": 2}).json()
    assert len(r["items"]) == 2 and r["total"] == total
    assert parent_client.get("/audit", params={"child_id": child, "limit": 101}).status_code == 422
    assert parent_client.get("/audit", params={"child_id": child, "limit": 0}).status_code == 422
    assert parent_client.get("/audit", params={"child_id": child, "offset": -1}).status_code == 422


def test_child_device_can_read_audit(parent_client, child, dev):
    post_policy(parent_client, child)
    r = dev.get("/audit", params={"child_id": child})
    assert r.status_code == 200 and r.json()["total"] >= 1


def test_audit_foreign_child_404(parent_client_b, child_of_a):
    assert parent_client_b.get("/audit", params={"child_id": child_of_a}).status_code == 404


def test_no_audit_write_endpoints(client):
    for m in ("delete", "put", "patch", "post"):
        assert getattr(client, m)("/audit").status_code in (401, 405)
    assert client.delete("/audit").status_code == 405


def test_erase_data_removes_events_and_queues_erase_cache(
    parent_client, child, dev, db, client, device_client
):
    post(dev, [ev(1), ev(2), ev(3)])
    other = parent_client.post("/children", json={"name": "Other", "birth_year": 2014}).json()["id"]
    code = parent_client.post("/enroll/pairing-codes", json={"child_id": other}).json()["code"]
    claim = client.post("/enroll/claim", json={"code": code, "fingerprint": "fp-2", "device_name": "PC2"})
    other_dev = device_client(claim.json()["access_token"])
    post(other_dev, [ev(10)])

    r = parent_client.post(f"/children/{child}/erase-data")
    assert r.status_code == 200 and r.json() == {"deleted_events": 3}
    rows = db.scalars(select(Event)).all()
    assert len(rows) == 1 and rows[0].child_id == other
    assert [c["type"] for c in hb(dev).json()["pending_commands"]] == ["erase_cache"]
    assert hb(other_dev).json()["pending_commands"] == []


def test_erase_audit_has_count_only(parent_client, child, dev, db):
    post(dev, [ev(1), ev(2)])
    parent_client.post(f"/children/{child}/erase-data")
    row = db.scalars(select(AuditLog).where(AuditLog.action == "child.erase_data")).one()
    assert json.loads(row.new_value_json) == {"deleted_events": 2}
    assert row.old_value_json is None and row.child_id == child
    assert "chrome" not in (row.new_value_json or "")


def test_erase_foreign_child_404(parent_client_b, child_of_a):
    assert parent_client_b.post(f"/children/{child_of_a}/erase-data").status_code == 404


def test_app_starts_and_stops_with_retention_task(settings):
    app = create_app(settings)
    with TestClient(app, base_url="https://testserver") as c:
        assert c.get("/health").status_code == 200
    app.state.engine.dispose()
