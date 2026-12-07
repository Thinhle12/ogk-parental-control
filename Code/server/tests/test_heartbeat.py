import pytest

from app.models import Device
from tests.test_policy import make_rules, post_policy


@pytest.fixture
def dev(enrolled_device, device_client):
    return device_client(enrolled_device[1])


def hb(c, version=None, quota=0, status="ok"):
    return c.post("/heartbeat", json={"policy_version": version, "quota_used_today_sec": quota, "status": status})


def test_heartbeat_reports_policy_changed(parent_client, child, dev):
    post_policy(parent_client, child)
    post_policy(parent_client, child, make_rules(60))
    body = hb(dev, 1).json()
    assert body["policy_version_current"] == 2 and body["policy_changed"] is True


def test_heartbeat_same_version_not_changed(parent_client, child, dev):
    post_policy(parent_client, child)
    body = hb(dev, 1).json()
    assert body["policy_version_current"] == 1 and body["policy_changed"] is False


def test_agent_without_policy_told_changed(parent_client, child, dev):
    post_policy(parent_client, child)
    assert hb(dev, None).json()["policy_changed"] is True


def test_heartbeat_no_policy(dev):
    body = hb(dev, None).json()
    assert body == {"policy_version_current": None, "policy_changed": False, "pending_commands": []}


def test_pending_commands_listed_in_order(parent_client, enrolled_device, dev):
    did = enrolled_device[0]
    a = parent_client.post("/commands", json={"device_id": did, "type": "lock_now"}).json()["id"]
    b = parent_client.post(
        "/commands", json={"device_id": did, "type": "extend_minutes", "payload": {"minutes": 15}}
    ).json()["id"]
    cmds = hb(dev).json()["pending_commands"]
    assert [c["id"] for c in cmds] == [a, b]
    assert cmds[0]["type"] == "lock_now" and cmds[0]["payload"] == {} and "created_at" in cmds[0]
    assert cmds[1]["payload"] == {"minutes": 15}
    for c in cmds:
        assert dev.post(f"/commands/{c['id']}/ack").status_code == 204
    assert hb(dev).json()["pending_commands"] == []


def test_unacked_command_redelivered_until_acked(parent_client, enrolled_device, dev):
    cid = parent_client.post("/commands", json={"device_id": enrolled_device[0], "type": "lock_now"}).json()["id"]
    assert [c["id"] for c in hb(dev).json()["pending_commands"]] == [cid]
    assert [c["id"] for c in hb(dev).json()["pending_commands"]] == [cid]
    assert dev.post(f"/commands/{cid}/ack").status_code == 204
    assert hb(dev).json()["pending_commands"] == []


def test_delivered_at_keeps_first_delivery(parent_client, enrolled_device, dev, db, frozen_now):
    from app.models import Command

    cid = parent_client.post("/commands", json={"device_id": enrolled_device[0], "type": "lock_now"}).json()["id"]
    hb(dev)
    first = frozen_now.value
    frozen_now.advance(minutes=5)
    hb(dev)
    db.expire_all()
    assert db.get(Command, cid).delivered_at == first


def test_acked_commands_not_returned(parent_client, enrolled_device, dev):
    a = parent_client.post("/commands", json={"device_id": enrolled_device[0], "type": "lock_now"}).json()["id"]
    b = parent_client.post("/commands", json={"device_id": enrolled_device[0], "type": "unlock"}).json()["id"]
    dev.post(f"/commands/{a}/ack")
    assert [c["id"] for c in hb(dev).json()["pending_commands"]] == [b]


def test_commands_not_leaked_to_other_device(parent_client, enrolled_device, dev, client, device_client):
    cid = parent_client.post("/children", json={"name": "Bo", "birth_year": 2016}).json()["id"]
    code = parent_client.post("/enroll/pairing-codes", json={"child_id": cid}).json()["code"]
    other = device_client(
        client.post("/enroll/claim", json={"code": code, "fingerprint": "fp-o", "device_name": "O"}).json()["access_token"]
    )
    parent_client.post("/commands", json={"device_id": enrolled_device[0], "type": "lock_now"})
    assert hb(other).json()["pending_commands"] == []
    assert len(hb(dev).json()["pending_commands"]) == 1


def test_heartbeat_updates_last_seen(enrolled_device, dev, db, frozen_now):
    assert hb(dev).status_code == 200
    assert db.get(Device, enrolled_device[0]).last_seen_at == frozen_now.value


def test_heartbeat_validation_and_auth(dev, client):
    assert hb(dev, quota=-1).status_code == 422
    assert hb(dev, status="x" * 33).status_code == 422
    assert hb(client).status_code == 401
