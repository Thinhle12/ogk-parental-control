import time

import pytest
from starlette.websockets import WebSocketDisconnect

from app.models import Command
from app.security.tokens import ACCESS_TTL

RULES = {
    "daily_quota": {"weekday_minutes": 120, "weekend_minutes": 240},
    "weekly_schedule": [[True] * 48 for _ in range(7)],
    "app_rules": [],
    "domain_rules": [],
    "safe_search_enforced": True,
    "offline_fallback": "fail_open",
    "offline_fallback_after_days": 3,
}


def connect(client, token):
    return client.websocket_connect("/ws/device", headers={"Authorization": f"Bearer {token}"})


def post_lock(parent_client, device_id):
    r = parent_client.post("/commands", json={"device_id": device_id, "type": "lock_now"})
    assert r.status_code == 201
    return r.json()["id"]


def close_code(ws) -> int:
    with pytest.raises(WebSocketDisconnect) as exc:
        ws.receive_json()
    return exc.value.code


def wait_until(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def wait_connected(client, device_id):
    assert wait_until(lambda: client.app.state.hub.is_connected(device_id))


def test_valid_token_connects(client, enrolled_device):
    device_id, access, _ = enrolled_device
    with connect(client, access):
        wait_connected(client, device_id)
    assert wait_until(lambda: not client.app.state.hub.is_connected(device_id))


@pytest.mark.parametrize("header", [None, "Bearer not-a-token", "Basic abc", "Bearer "])
def test_bad_token_closes_4401(client, enrolled_device, header):
    headers = {} if header is None else {"Authorization": header}
    with client.websocket_connect("/ws/device", headers=headers) as ws:
        assert close_code(ws) == 4401
    assert not client.app.state.hub.is_connected(enrolled_device[0])


def test_token_in_query_string_is_not_accepted(client, enrolled_device):
    with client.websocket_connect(f"/ws/device?token={enrolled_device[1]}") as ws:
        assert close_code(ws) == 4401


def test_expired_token_closes_4401(frozen_now, client, enrolled_device):
    _, access, _ = enrolled_device
    frozen_now.advance(seconds=ACCESS_TTL.total_seconds() + 1)
    with connect(client, access) as ws:
        assert close_code(ws) == 4401


def test_revoked_device_closes_4403(client, parent_client, enrolled_device):
    device_id, access, _ = enrolled_device
    assert parent_client.post(f"/devices/{device_id}/revoke").status_code == 204
    with connect(client, access) as ws:
        assert close_code(ws) == 4403


def test_second_connection_replaces_first_with_4000(client, parent_client, enrolled_device):
    device_id, access, _ = enrolled_device
    with connect(client, access) as first:
        wait_connected(client, device_id)
        hub = client.app.state.hub
        old = hub.current(device_id)
        with connect(client, access) as second:
            assert close_code(first) == 4000
            assert wait_until(lambda: hub.current(device_id) not in (None, old))
            cid = post_lock(parent_client, device_id)
            msg = second.receive_json()
            assert msg["type"] == "command" and msg["id"] == cid


def test_pending_commands_sent_on_connect(client, parent_client, enrolled_device):
    device_id, access, _ = enrolled_device
    c1 = post_lock(parent_client, device_id)
    r = parent_client.post(
        "/commands", json={"device_id": device_id, "type": "extend_minutes", "payload": {"minutes": 15}}
    )
    c2 = r.json()["id"]
    with connect(client, access) as ws:
        m1, m2 = ws.receive_json(), ws.receive_json()
    assert m1 == {
        "v": 1,
        "type": "command",
        "id": c1,
        "command": "lock_now",
        "payload": {},
        "created_at": m1["created_at"],
    }
    assert m1["created_at"].endswith("Z")
    assert (m2["id"], m2["command"], m2["payload"]) == (c2, "extend_minutes", {"minutes": 15})


def test_pending_commands_marked_delivered(client, parent_client, enrolled_device, db):
    device_id, access, _ = enrolled_device
    cid = post_lock(parent_client, device_id)
    with connect(client, access) as ws:
        ws.receive_json()
    db.expire_all()
    cmd = db.get(Command, cid)
    assert cmd.delivered_at is not None and cmd.acked_at is None


def test_command_created_while_connected_is_pushed(client, parent_client, enrolled_device):
    device_id, access, _ = enrolled_device
    with connect(client, access) as ws:
        wait_connected(client, device_id)
        cid = post_lock(parent_client, device_id)
        msg = ws.receive_json()
    assert (msg["v"], msg["type"], msg["id"], msg["command"]) == (1, "command", cid, "lock_now")


def test_ack_message_marks_command_acked(client, parent_client, enrolled_device, db):
    device_id, access, _ = enrolled_device
    cid = post_lock(parent_client, device_id)

    def acked() -> bool:
        db.expire_all()
        return db.get(Command, cid).acked_at is not None

    with connect(client, access) as ws:
        assert ws.receive_json()["id"] == cid
        ws.send_text("not json")
        ws.send_json({"v": 1, "type": "ack", "id": "x"})
        ws.send_json({"v": 1, "type": "ack", "id": 999999})
        ws.send_json({"v": 1, "type": "ack", "id": cid})
        assert wait_until(acked)
        assert client.app.state.hub.is_connected(device_id)


def test_ack_of_live_pushed_command_sets_delivered_at(client, parent_client, enrolled_device, db):
    """M5: a command pushed live (never marked delivered) gets delivered_at when its ack arrives."""
    device_id, access, _ = enrolled_device

    def acked() -> bool:
        db.expire_all()
        return db.get(Command, cid).acked_at is not None

    with connect(client, access) as ws:
        wait_connected(client, device_id)
        cid = post_lock(parent_client, device_id)
        assert ws.receive_json()["id"] == cid
        db.expire_all()
        assert db.get(Command, cid).delivered_at is None  # live push does not mark it
        ws.send_json({"v": 1, "type": "ack", "id": cid})
        assert wait_until(acked)
    db.expire_all()
    c = db.get(Command, cid)
    assert c.delivered_at is not None and c.delivered_at <= c.acked_at


def test_ack_of_other_devices_command_is_ignored(client, parent_client, enrolled_device, db):
    device_id, access, _ = enrolled_device
    cid_other = parent_client.post("/children", json={"name": "Bo", "birth_year": 2016}).json()["id"]
    code = parent_client.post("/enroll/pairing-codes", json={"child_id": cid_other}).json()["code"]
    other_id = client.post("/enroll/claim", json={"code": code, "fingerprint": "fp-o", "device_name": "O"}).json()[
        "device_id"
    ]
    foreign = post_lock(parent_client, other_id)
    own = post_lock(parent_client, device_id)
    with connect(client, access) as ws:
        assert ws.receive_json()["id"] == own
        ws.send_json({"v": 1, "type": "ack", "id": foreign})
        ws.send_json({"v": 1, "type": "ack", "id": own})

        def own_acked() -> bool:
            db.expire_all()
            return db.get(Command, own).acked_at is not None

        assert wait_until(own_acked)
    db.expire_all()
    assert db.get(Command, foreign).acked_at is None


def test_policy_created_pushes_policy_changed(client, parent_client, enrolled_device, child):
    device_id, access, _ = enrolled_device
    with connect(client, access) as ws:
        wait_connected(client, device_id)
        r = parent_client.post("/policy", json={"child_id": child, "rules": RULES})
        assert r.status_code == 201
        assert ws.receive_json() == {"v": 1, "type": "policy_changed", "version": r.json()["version"]}


def test_revoke_closes_connection_4403(client, parent_client, enrolled_device):
    device_id, access, _ = enrolled_device
    with connect(client, access) as ws:
        wait_connected(client, device_id)
        assert parent_client.post(f"/devices/{device_id}/revoke").status_code == 204
        assert close_code(ws) == 4403


def test_token_expiry_timer_closes_4401(frozen_now, client, enrolled_device):
    device_id, access, _ = enrolled_device
    # the token has 0.3 s left when the socket opens; the server must close it when that runs out
    frozen_now.advance(seconds=ACCESS_TTL.total_seconds() - 0.3)
    started = time.monotonic()
    with connect(client, access) as ws:
        assert close_code(ws) == 4401
    assert time.monotonic() - started < 5


def test_notify_after_disconnect_is_harmless(client, parent_client, enrolled_device, child):
    device_id, access, _ = enrolled_device
    hub = client.app.state.hub
    with connect(client, access):
        wait_connected(client, device_id)
    assert wait_until(lambda: not hub.is_connected(device_id))
    post_lock(parent_client, device_id)
    assert parent_client.post("/policy", json={"child_id": child, "rules": RULES}).status_code == 201
    hub.notify_policy_changed(device_id, 1)
    hub.close(device_id, 4403)
    hub.notify_policy_changed(424242, 1)
    hub.close(424242, 4000)
    assert parent_client.post(f"/devices/{device_id}/revoke").status_code == 204


def test_uvicorn_keepalive_is_ping_20s_timeout_20s():
    # keepalive is protocol ping/pong done by uvicorn's websockets implementation; pin its defaults
    import uvicorn

    from app.realtime import PING_INTERVAL_SEC, PING_TIMEOUT_SEC

    config = uvicorn.Config("app.main:create_app", factory=True)
    assert (config.ws_ping_interval, config.ws_ping_timeout) == (PING_INTERVAL_SEC, PING_TIMEOUT_SEC) == (20.0, 20.0)


def test_revoke_during_handshake_still_closes_4403(client, parent_client, enrolled_device, monkeypatch):
    from app.routers import ws as ws_router

    device_id, access, _ = enrolled_device
    real = ws_router._authenticate

    def auth_then_revoke(session_factory, token):
        result = real(session_factory, token)  # token still valid here...
        assert parent_client.post(f"/devices/{device_id}/revoke").status_code == 204  # ...revoked before register
        return result

    hub = client.app.state.hub
    ended = []
    real_unregister = hub.unregister
    monkeypatch.setattr(hub, "unregister", lambda conn: (ended.append(conn), real_unregister(conn)))
    monkeypatch.setattr(ws_router, "_authenticate", auth_then_revoke)
    with connect(client, access) as ws:
        # the server must end the session by itself; checked first so a regression fails, not hangs
        assert wait_until(lambda: ended)
        assert close_code(ws) == 4403
