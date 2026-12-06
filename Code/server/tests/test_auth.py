from datetime import timedelta

from app.security.passwords import hash_password, verify_password

PW = "correct-horse-battery"


def _reg(client, email="a@x.com", pw=PW):
    return client.post("/auth/register", json={"email": email, "password": pw})


def _login(client, email="a@x.com", pw=PW):
    return client.post("/auth/login", json={"email": email, "password": pw})


def test_register_ok(client):
    r = _reg(client, " A@X.com ")
    assert r.status_code == 201
    assert r.json()["email"] == "a@x.com"


def test_register_rejects_short_password(client):
    r = _reg(client, pw="123456789")
    assert r.status_code == 422
    assert r.json()["error_code"] == "PASSWORD_TOO_SHORT"


def test_register_duplicate_email(client):
    assert _reg(client, "A@x.com").status_code == 201
    r = _reg(client, "a@x.com ")
    assert r.status_code == 409
    assert r.json()["error_code"] == "EMAIL_TAKEN"


def test_login_sets_secure_cookies(client):
    _reg(client)
    r = _login(client)
    assert r.status_code == 200
    assert "parent_id" in r.json()
    sc = r.headers.get_list("set-cookie")
    assert any(c.startswith("session=") and "HttpOnly" in c and "Secure" in c and "samesite=lax" in c.lower() for c in sc)
    assert any(c.startswith("csrf_token=") and "HttpOnly" not in c for c in sc)


def test_login_wrong_password_and_unknown_email(client):
    _reg(client)
    for email, pw in (("a@x.com", "wrong-password-1"), ("nobody@x.com", PW)):
        r = _login(client, email, pw)
        assert r.status_code == 401
        assert r.json()["error_code"] == "INVALID_CREDENTIALS"


def test_lockout_after_5_failures(client, frozen_now):
    _reg(client)
    for _ in range(5):
        assert _login(client, pw="wrong-password-1").status_code == 401
    r = _login(client)
    assert r.status_code == 423
    assert r.json()["error_code"] == "ACCOUNT_LOCKED"
    frozen_now.advance(minutes=15, seconds=1)
    assert _login(client).status_code == 200


def test_successful_login_resets_failure_count(client):
    _reg(client)
    for _ in range(4):
        _login(client, pw="wrong-password-1")
    assert _login(client).status_code == 200
    for _ in range(4):
        assert _login(client, pw="wrong-password-1").status_code == 401
    assert _login(client).status_code == 200


def test_login_rate_limit_per_ip(client):
    for i in range(20):
        assert _login(client, f"u{i}@x.com").status_code == 401
    r = _login(client, "u21@x.com")
    assert r.status_code == 429
    assert r.json()["error_code"] == "RATE_LIMITED"


def test_login_with_malformed_stored_hash_is_401_not_500(client, db):
    from app.models import Parent

    db.add(Parent(email="bad@x.com", password_hash="not-a-hash"))
    db.commit()
    assert _login(client, "bad@x.com").status_code == 401


def test_verify_password_malformed_hash_returns_false():
    assert verify_password("x", "garbage") is False
    assert verify_password("x", "") is False
    assert verify_password("pw-long-enough", hash_password("pw-long-enough")) is True


def test_write_without_csrf_rejected(parent_client):
    del parent_client.headers["X-CSRF-Token"]
    r = parent_client.post("/children", json={"name": "Kid", "birth_year": 2015})
    assert r.status_code == 403
    assert r.json()["error_code"] == "CSRF_FAILED"


def test_write_with_wrong_csrf_rejected(parent_client):
    parent_client.headers["X-CSRF-Token"] = "nope"
    assert parent_client.post("/children", json={"name": "Kid", "birth_year": 2015}).status_code == 403


def test_unauthenticated_is_401(client):
    r = client.get("/children")
    assert r.status_code == 401
    assert r.json()["error_code"] == "NOT_AUTHENTICATED"


def test_logout_revokes_server_side(parent_client, client):
    old = parent_client.cookies.get("session")
    assert parent_client.post("/auth/logout").status_code == 204
    fresh = type(parent_client)(client.app, base_url="https://testserver", raise_server_exceptions=False)
    fresh.cookies.set("session", old)
    assert fresh.get("/children").status_code == 401


def test_session_expires_after_12h(frozen_now, parent_client):
    assert parent_client.get("/children").status_code == 200
    frozen_now.advance(hours=12, seconds=1)
    assert parent_client.get("/children").status_code == 401


def test_unknown_route_is_flat_404(client):
    r = client.get("/nope")
    assert r.status_code == 404
    assert r.json()["error_code"] == "NOT_FOUND"
    assert set(r.json()) == {"error_code", "message"}


def test_wrong_method_is_flat_405(client):
    r = client.post("/health")
    assert r.status_code == 405
    assert r.json()["error_code"] == "METHOD_NOT_ALLOWED"
    assert set(r.json()) == {"error_code", "message"}
