import pytest

from tests.test_heartbeat import hb


@pytest.fixture
def dev(enrolled_device, device_client):
    return device_client(enrolled_device[1])


def make_request(dev, type="extend_time", message="please"):
    r = dev.post("/requests", json={"type": type, "message": message})
    assert r.status_code == 201
    return r.json()["id"]


def resolve(pc, rid, decision="approved", msg="ok", **extra):
    return pc.post(f"/requests/{rid}/resolve", json={"decision": decision, "response_message": msg, **extra})


def test_create_request_pending(dev):
    r = dev.post("/requests", json={"type": "extend_time", "message": "more"})
    assert r.status_code == 201 and r.json()["status"] == "pending"


def test_approve_extend_time_queues_command(parent_client, dev):
    rid = make_request(dev)
    r = resolve(parent_client, rid, minutes=20)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    cmds = hb(dev).json()["pending_commands"]
    assert len(cmds) == 1 and cmds[0]["type"] == "extend_minutes" and cmds[0]["payload"] == {"minutes": 20}


def test_deny_has_response_and_no_command(parent_client, dev, child):
    rid = make_request(dev)
    r = resolve(parent_client, rid, "denied", "not now")
    assert r.status_code == 200 and r.json()["status"] == "denied"
    assert hb(dev).json()["pending_commands"] == []
    item = parent_client.get(f"/requests?child_id={child}").json()[0]
    assert item["response_message"] == "not now" and item["status"] == "denied"


def test_approve_unblock_mistake_no_command(parent_client, dev):
    rid = make_request(dev, "unblock_mistake")
    assert resolve(parent_client, rid).status_code == 200
    assert hb(dev).json()["pending_commands"] == []


def test_resolve_twice_409(parent_client, dev):
    rid = make_request(dev)
    assert resolve(parent_client, rid).status_code == 200
    r = resolve(parent_client, rid, "denied")
    assert r.status_code == 409 and r.json()["error_code"] == "REQUEST_ALREADY_RESOLVED"
    assert len(hb(dev).json()["pending_commands"]) == 1


def test_resolve_requires_response_message(parent_client, dev):
    rid = make_request(dev)
    assert resolve(parent_client, rid, msg="").status_code == 422


def test_child_device_sees_response(parent_client, dev, child):
    rid = make_request(dev)
    resolve(parent_client, rid, "denied", "later")
    items = dev.get(f"/requests?child_id={child}&status=denied").json()
    assert [i["id"] for i in items] == [rid] and items[0]["response_message"] == "later"
    assert dev.get(f"/requests?child_id={child}&status=pending").json() == []


def test_list_newest_first(parent_client, dev, child):
    a, b = make_request(dev), make_request(dev)
    assert [i["id"] for i in parent_client.get(f"/requests?child_id={child}").json()] == [b, a]


def test_foreign_parent_resolve_404(parent_client_b, dev, child):
    rid = make_request(dev)
    assert resolve(parent_client_b, rid).status_code == 404
    assert parent_client_b.get(f"/requests?child_id={child}").status_code == 404


def test_resolve_is_audited(parent_client, dev, db):
    from app.models import AuditLog

    rid = make_request(dev)
    resolve(parent_client, rid)
    assert db.query(AuditLog).filter_by(action="request.resolve", target_id=rid).count() == 1


def test_resolve_requires_parent(dev):
    rid = make_request(dev)
    assert resolve(dev, rid).status_code in (401, 403)


def test_approve_extend_for_revoked_device_resolves_without_command(parent_client, enrolled_device, device_client, db):
    from app.models import Command

    dev = device_client(enrolled_device[1])
    rid = dev.post("/requests", json={"type": "extend_time", "message": "pls"}).json()["id"]
    assert parent_client.post(f"/devices/{enrolled_device[0]}/revoke").status_code == 204
    r = parent_client.post(
        f"/requests/{rid}/resolve", json={"decision": "approved", "response_message": "ok", "minutes": 15}
    )
    assert r.status_code == 200 and r.json()["status"] == "approved"
    assert db.query(Command).count() == 0
