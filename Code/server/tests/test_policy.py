import json

import pytest

from app.models import AuditLog, Policy
from app.security.signing import verify_policy


def make_rules(weekday=120, **over):
    rules = {
        "daily_quota": {"weekday_minutes": weekday, "weekend_minutes": 240},
        "weekly_schedule": [[True] * 48 for _ in range(7)],
        "app_rules": [],
        "domain_rules": [{"domain": "Ví-dụ.com.", "action": "block", "category": "game"}],
        "safe_search_enforced": True,
        "offline_fallback": "fail_open",
        "offline_fallback_after_days": 3,
    }
    rules.update(over)
    return rules


def post_policy(c, child_id, rules=None):
    return c.post("/policy", json={"child_id": child_id, "rules": rules or make_rules()})


@pytest.fixture
def child_b(parent_client, client):
    from app.models import AuditLog, Policy

    child_id = parent_client.post("/children", json={"name": "Bo", "birth_year": 2016}).json()["id"]
    with client.app.state.SessionLocal() as session:  # these tests start from "no policy yet"
        session.query(Policy).filter_by(child_id=child_id).delete()
        session.query(AuditLog).filter_by(child_id=child_id, action="policy.update").delete()
        session.commit()
    return child_id


@pytest.fixture
def device_b(parent_client, client, child_b, device_client):
    code = parent_client.post("/enroll/pairing-codes", json={"child_id": child_b}).json()["code"]
    r = client.post("/enroll/claim", json={"code": code, "fingerprint": "fp-b", "device_name": "PC-B"})
    assert r.status_code == 201
    return device_client(r.json()["access_token"])


@pytest.fixture
def dev(enrolled_device, device_client):
    return device_client(enrolled_device[1])


def test_version_increments_per_child(parent_client, child, child_b):
    assert post_policy(parent_client, child).json()["version"] == 1
    r = post_policy(parent_client, child, make_rules(60))
    assert r.status_code == 201 and r.json()["version"] == 2 and "policy_id" in r.json()
    assert post_policy(parent_client, child_b).json()["version"] == 1


def test_only_latest_active(parent_client, child, db):
    for _ in range(3):
        post_policy(parent_client, child)
    rows = db.query(Policy).filter_by(child_id=child).order_by(Policy.version).all()
    assert [(p.version, p.is_active) for p in rows] == [(1, False), (2, False), (3, True)]


def test_signature_verifies_with_returned_public_key(parent_client, child, dev):
    post_policy(parent_client, child)
    b = dev.get("/policy/current").json()
    assert verify_policy(b["server_public_key"], b["version"], b["rules_json"], b["signature"])
    assert json.loads(b["rules_json"])["domain_rules"][0]["domain"] == "ví-dụ.com"


def test_tampered_rules_fail_verification(parent_client, child, dev):
    post_policy(parent_client, child)
    b = dev.get("/policy/current").json()
    tampered = b["rules_json"].replace('"weekday_minutes":120', '"weekday_minutes":1440')
    assert tampered != b["rules_json"]
    assert not verify_policy(b["server_public_key"], b["version"], tampered, b["signature"])


def test_audit_has_old_and_new(parent_client, child, db):
    post_policy(parent_client, child, make_rules(120))
    post_policy(parent_client, child, make_rules(60))
    rows = db.query(AuditLog).filter_by(action="policy.update", child_id=child).order_by(AuditLog.id).all()
    assert len(rows) == 2
    assert rows[0].old_value_json is None
    assert json.loads(rows[1].old_value_json) == json.loads(rows[0].new_value_json)
    assert json.loads(rows[1].new_value_json)["daily_quota"]["weekday_minutes"] == 60


def test_invalid_rules_422(parent_client, child):
    r = post_policy(parent_client, child, make_rules(weekly_schedule=[[True] * 47] * 7))
    assert r.status_code == 422 and r.json()["error_code"] == "VALIDATION_ERROR"


def test_post_foreign_child_404(parent_client_b, child_of_a):
    assert post_policy(parent_client_b, child_of_a).status_code == 404


def test_no_policy_404(dev):
    r = dev.get("/policy/current")
    assert r.status_code == 404 and r.json()["error_code"] == "POLICY_NOT_FOUND"


def test_device_gets_only_own_child_policy(parent_client, child, device_b):
    post_policy(parent_client, child)
    r = device_b.get("/policy/current")
    assert r.status_code == 404 and r.json()["error_code"] == "POLICY_NOT_FOUND"


def test_current_requires_device(parent_client, client):
    assert client.get("/policy/current").status_code == 401
    assert parent_client.get("/policy/current").status_code == 401


def test_history_readable_by_child_device(parent_client, child, dev):
    post_policy(parent_client, child)
    post_policy(parent_client, child)
    r = dev.get(f"/policy/history?child_id={child}")
    assert r.status_code == 200
    body = r.json()
    assert [h["version"] for h in body] == [2, 1]
    assert body[0]["is_active"] is True and body[1]["is_active"] is False
    assert set(body[0]) == {"version", "created_by_parent_id", "created_at", "is_active", "rules_json"}
    assert parent_client.get(f"/policy/history?child_id={child}").status_code == 200


def test_history_foreign_child_404(parent_client_b, child_of_a):
    assert parent_client_b.get(f"/policy/history?child_id={child_of_a}").status_code == 404


def test_history_other_childs_device_404(child, device_b):
    assert device_b.get(f"/policy/history?child_id={child}").status_code == 404


def test_concurrent_version_clash_maps_to_409(parent_client, child, client, monkeypatch):
    from app.services import policy_service

    real_sign = policy_service.sign_policy

    def racing_sign(priv, version, canonical):
        # a concurrent request commits the same version between our max() read and our flush
        s = client.app.state.SessionLocal()
        s.add(Policy(child_id=child, version=version, rules_json="{}", signature="x", is_active=True))
        s.commit()
        s.close()
        return real_sign(priv, version, canonical)

    monkeypatch.setattr(policy_service, "sign_policy", racing_sign)
    r = post_policy(parent_client, child)
    assert r.status_code == 409
    assert r.json()["error_code"] == "POLICY_CONFLICT" and set(r.json()) == {"error_code", "message"}
    monkeypatch.undo()
    r = post_policy(parent_client, child)  # session usable after the rollback
    assert r.status_code == 201 and r.json()["version"] == 2


def _app_rule(name="game.exe", i=0):
    return {"process_name": name, "sha256": None, "action": "block", "category": "game"}


def test_policy_rejects_more_than_500_app_rules(parent_client, child):
    rules = make_rules(app_rules=[_app_rule(f"a{i}.exe") for i in range(501)])
    r = post_policy(parent_client, child, rules)
    assert r.status_code == 422 and r.json()["error_code"] == "VALIDATION_ERROR"


def test_policy_accepts_500_app_rules(parent_client, child):
    rules = make_rules(app_rules=[_app_rule(f"a{i}.exe") for i in range(500)])
    assert post_policy(parent_client, child, rules).status_code == 201


@pytest.mark.parametrize("name", ["a/b.exe", "a" + chr(92) + "b.exe", "x" * 261])
def test_policy_rejects_bad_process_name(parent_client, child, name):
    r = post_policy(parent_client, child, make_rules(app_rules=[_app_rule(name)]))
    assert r.status_code == 422 and r.json()["error_code"] == "VALIDATION_ERROR"


def test_policy_accepts_plain_process_name_260(parent_client, child):
    rules = make_rules(app_rules=[_app_rule("x" * 260)])
    assert post_policy(parent_client, child, rules).status_code == 201


def test_categories_list_the_blockable_groups_for_a_parent(parent_client):
    r = parent_client.get("/policy/categories")
    assert r.status_code == 200
    data = r.json()
    assert set(data) == {"social", "game", "entertainment", "restricted"}
    assert "facebook.com" in data["social"] and "roblox.com" in data["game"]
    assert all(domains == sorted(domains) and domains for domains in data.values())


def test_categories_need_a_logged_in_parent(client):
    assert client.get("/policy/categories").status_code == 401
