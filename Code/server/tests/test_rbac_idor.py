"""Cross-parent IDOR sweep: parent B must get 404 on every endpoint when given parent A's ids, and A's data
must stay untouched. Also guards future routes via a route-coverage test."""
import re

import pytest
from sqlalchemy import func, select

from app.models import AuditLog, ChildRequest, Command, Device, Event, PairingCode, Policy
from tests.test_events import ev
from tests.test_policy import make_rules

# (method, path template, body factory taking the A-world ids dict)
PARENT_CASES = [
    ("POST", "/enroll/pairing-codes", lambda w: {"child_id": w["child"]}),
    ("POST", "/devices/{device_id}/revoke", lambda w: None),
    ("POST", "/policy", lambda w: {"child_id": w["child"], "rules": make_rules(30)}),
    ("GET", "/policy/history?child_id={child}", lambda w: None),
    ("POST", "/commands", lambda w: {"device_id": w["device_id"], "type": "lock_now"}),
    ("GET", "/requests?child_id={child}", lambda w: None),
    ("POST", "/requests/{request_id}/resolve",
     lambda w: {"decision": "approved", "response_message": "ok", "minutes": 15}),
    ("GET", "/reports/summary?child_id={child}&range=week", lambda w: None),
    ("GET", "/audit?child_id={child}", lambda w: None),
    ("POST", "/children/{child}/erase-data", lambda w: None),
    ("GET", "/children/{child}/devices", lambda w: None),
]

# Read endpoints a device of another child must not reach with A's child_id.
READER_PATHS = [
    "/reports/summary?child_id={child}",
    "/audit?child_id={child}",
    "/policy/history?child_id={child}",
    "/requests?child_id={child}",
]

# Device-authenticated write endpoints (scoped to the token's own device/child, no foreign id taken from caller).
DEVICE_WRITES = {
    ("POST", "/events"),
    ("POST", "/heartbeat"),
    ("POST", "/requests"),
    ("POST", "/commands/{command_id}/ack"),
}
# Parent writes that take no foreign resource id (they only create resources owned by the caller).
OWN_RESOURCE_WRITES = {("POST", "/children")}
EXEMPT_PREFIXES = ("/auth/",)
# Admin routes are role-gated (not owner-gated); tests/test_admin.py proves parent -> 403.
EXEMPT = {("POST", "/enroll/claim"), ("POST", "/enroll/refresh"), ("POST", "/admin/accounts/{parent_id}/unlock")}


def _fmt(template: str, world: dict) -> str:
    return template.format(**world)


@pytest.fixture
def world(parent_client, parent_client_b, device_client, client):
    def build(pc, name):
        child = pc.post("/children", json={"name": name, "birth_year": 2014}).json()["id"]
        code = pc.post("/enroll/pairing-codes", json={"child_id": child}).json()["code"]
        r = client.post("/enroll/claim", json={"code": code, "fingerprint": f"fp-{name}", "device_name": name})
        assert r.status_code == 201
        body = r.json()
        dev = device_client(body["access_token"])
        assert pc.post("/policy", json={"child_id": child, "rules": make_rules(60)}).status_code == 201
        assert dev.post("/events", json={"events": [ev(1)]}).status_code == 200
        request_id = dev.post("/requests", json={"type": "extend_time", "message": "pls"}).json()["id"]
        command_id = pc.post("/commands", json={"device_id": body["device_id"], "type": "lock_now"}).json()["id"]
        return {
            "child": child, "device_id": body["device_id"], "request_id": request_id,
            "command_id": command_id, "dev": dev,
        }

    return {"a": build(parent_client, "A"), "b": build(parent_client_b, "B")}


def _snapshot(db):
    db.expire_all()
    count = lambda model: db.scalar(select(func.count()).select_from(model))  # noqa: E731
    return {
        "events": count(Event),
        "commands": count(Command),
        "policies": count(Policy),
        "devices": count(Device),
        "requests": count(ChildRequest),
        "audit": count(AuditLog),
        "pairing_codes": count(PairingCode),
        "revoked": sorted((d.id, d.revoked_at) for d in db.scalars(select(Device))),
        "request_status": sorted((r.id, r.status) for r in db.scalars(select(ChildRequest))),
        "cmd_acked": sorted((c.id, c.acked_at, c.delivered_at) for c in db.scalars(select(Command))),
        "active_policies": sorted((p.id, p.is_active) for p in db.scalars(select(Policy))),
    }


@pytest.mark.parametrize("method,template,body", PARENT_CASES, ids=[f"{m} {t}" for m, t, _ in PARENT_CASES])
def test_parent_b_cannot_touch_a(method, template, body, world, parent_client_b, db):
    a = world["a"]
    before = _snapshot(db)
    path = _fmt(template, a)
    payload = body(a)
    r = parent_client_b.request(method, path, json=payload) if payload is not None else parent_client_b.request(method, path)
    assert r.status_code == 404, r.text
    assert r.json()["error_code"] == "NOT_FOUND"
    assert _snapshot(db) == before


@pytest.mark.parametrize("template", READER_PATHS)
def test_foreign_child_device_cannot_read_a(template, world):
    r = world["b"]["dev"].get(_fmt(template, world["a"]))
    assert r.status_code == 404, r.text


@pytest.mark.parametrize("template", READER_PATHS)
def test_device_can_read_own_child(template, world):
    r = world["a"]["dev"].get(_fmt(template, world["a"]))
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("method,template,body", PARENT_CASES, ids=[f"{m} {t}" for m, t, _ in PARENT_CASES])
def test_unauthenticated_gets_401(method, template, body, world, client):
    from fastapi.testclient import TestClient

    anon = TestClient(client.app, base_url="https://testserver", raise_server_exceptions=False)
    a = world["a"]
    payload = body(a)
    path = _fmt(template, a)
    r = anon.request(method, path, json=payload) if payload is not None else anon.request(method, path)
    assert r.status_code == 401


@pytest.mark.parametrize(
    "method,template,body",
    [c for c in PARENT_CASES if c[0] == "POST"],
    ids=[f"{m} {t}" for m, t, _ in PARENT_CASES if m == "POST"],
)
def test_device_cannot_call_parent_only_writes(method, template, body, world):
    a = world["a"]
    payload = body(a)
    path = _fmt(template, a)
    r = a["dev"].request(method, path, json=payload) if payload is not None else a["dev"].request(method, path)
    assert r.status_code == 401


def test_device_cannot_post_policy(world):
    a = world["a"]
    r = a["dev"].post("/policy", json={"child_id": a["child"], "rules": make_rules(1)})
    assert r.status_code == 401


def test_device_b_cannot_ack_a_command(world, db):
    a, b = world["a"], world["b"]
    before = _snapshot(db)
    r = b["dev"].post(f"/commands/{a['command_id']}/ack")
    assert r.status_code == 404
    assert _snapshot(db) == before


def test_a_still_works_after_b_probing(world, parent_client):
    a = world["a"]
    assert parent_client.get(f"/requests?child_id={a['child']}").status_code == 200
    assert parent_client.post("/commands", json={"device_id": a["device_id"], "type": "unlock"}).status_code == 201


def _strip_names(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "{}", path)


def test_every_write_route_is_covered(client):
    covered = {(m, _strip_names(t.split("?")[0])) for m, t, _ in PARENT_CASES if m != "GET"}
    covered |= {(m, _strip_names(p)) for m, p in DEVICE_WRITES | OWN_RESOURCE_WRITES | EXEMPT}
    write_methods = {"post", "put", "patch", "delete"}
    # Included routers appear in app.routes as path-less wrappers in this FastAPI version; the OpenAPI schema lists every
    # route of the app and is the reliable source.
    uncovered = []
    for path, ops in client.app.openapi()["paths"].items():
        if path.startswith(EXEMPT_PREFIXES) or path == "/health":
            continue
        uncovered += [
            (m.upper(), path) for m in ops if m in write_methods and (m.upper(), _strip_names(path)) not in covered
        ]
    assert not uncovered, f"write routes without IDOR coverage: {uncovered}"
