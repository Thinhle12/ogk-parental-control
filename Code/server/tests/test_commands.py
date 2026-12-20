import pytest

from app.models import AuditLog, Command


@pytest.fixture
def dev(enrolled_device, device_client):
    return device_client(enrolled_device[1])


@pytest.fixture
def device_other(parent_client, client, device_client):
    cid = parent_client.post("/children", json={"name": "Bo", "birth_year": 2016}).json()["id"]
    code = parent_client.post("/enroll/pairing-codes", json={"child_id": cid}).json()["code"]
    r = client.post("/enroll/claim", json={"code": code, "fingerprint": "fp-o", "device_name": "PC-O"})
    assert r.status_code == 201
    return device_client(r.json()["access_token"])


def post_cmd(c, device_id, type, payload=None):
    body = {"device_id": device_id, "type": type}
    if payload is not None:
        body["payload"] = payload
    return c.post("/commands", json=body)


@pytest.mark.parametrize("payload", [None, {}, {"minutes": 0}, {"minutes": 241}, {"minutes": "5"}, {"minutes": True}])
def test_extend_minutes_requires_minutes(parent_client, enrolled_device, payload):
    r = post_cmd(parent_client, enrolled_device[0], "extend_minutes", payload)
    assert r.status_code == 422 and r.json()["error_code"] == "INVALID_PAYLOAD"


def test_extend_minutes_valid_and_audited(parent_client, enrolled_device, db):
    r = post_cmd(parent_client, enrolled_device[0], "extend_minutes", {"minutes": 240})
    assert r.status_code == 201 and set(r.json()) == {"id"}
    assert post_cmd(parent_client, enrolled_device[0], "extend_minutes", {"minutes": 1}).status_code == 201
    assert db.get(Command, r.json()["id"]).payload_json == '{"minutes": 240}'
    row = db.query(AuditLog).filter_by(action="command.create").first()
    assert row.actor_type == "parent" and row.target_type == "command" and row.ip_address


def test_other_types_reject_payload(parent_client, enrolled_device):
    assert post_cmd(parent_client, enrolled_device[0], "lock_now").status_code == 201
    assert post_cmd(parent_client, enrolled_device[0], "unlock").status_code == 201
    assert post_cmd(parent_client, enrolled_device[0], "cancel_unlock").status_code == 201
    r = post_cmd(parent_client, enrolled_device[0], "lock_now", {"minutes": 5})
    assert r.status_code == 422 and r.json()["error_code"] == "INVALID_PAYLOAD"


def test_erase_cache_not_creatable_manually(parent_client, enrolled_device):
    assert post_cmd(parent_client, enrolled_device[0], "erase_cache").status_code == 422


def test_command_to_foreign_device_404(parent_client_b, enrolled_device):
    assert post_cmd(parent_client_b, enrolled_device[0], "lock_now").status_code == 404


def test_command_requires_parent(dev, enrolled_device):
    assert post_cmd(dev, enrolled_device[0], "lock_now").status_code == 401


def test_ack_marks_and_is_idempotent(parent_client, enrolled_device, dev, db, frozen_now):
    cid = post_cmd(parent_client, enrolled_device[0], "lock_now").json()["id"]
    assert dev.post(f"/commands/{cid}/ack").status_code == 204
    first = db.get(Command, cid).acked_at
    assert first == frozen_now.value
    frozen_now.advance(minutes=5)
    assert dev.post(f"/commands/{cid}/ack").status_code == 204
    db.expire_all()
    assert db.get(Command, cid).acked_at == first


def test_ack_foreign_command_404(parent_client, enrolled_device, device_other):
    cid = post_cmd(parent_client, enrolled_device[0], "lock_now").json()["id"]
    assert device_other.post(f"/commands/{cid}/ack").status_code == 404
    assert device_other.post("/commands/9999/ack").status_code == 404


def test_create_command_is_flush_only(enrolled_device, db):
    from app.services import command_service
    from ogk_shared.enums import CommandType

    cmd = command_service.create_command(
        db, device_id=enrolled_device[0], type=CommandType.erase_cache, payload=None, parent_id=None, ip=None
    )
    assert cmd.id is not None
    db.rollback()
    assert db.query(Command).count() == 0
    assert db.query(AuditLog).filter_by(action="command.create").count() == 0


def test_command_to_revoked_device_409(parent_client, enrolled_device, db):
    assert parent_client.post(f"/devices/{enrolled_device[0]}/revoke").status_code == 204
    r = post_cmd(parent_client, enrolled_device[0], "lock_now")
    assert r.status_code == 409 and r.json()["error_code"] == "DEVICE_REVOKED"
    assert db.query(Command).count() == 0
