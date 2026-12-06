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


def test_login_rate_limit_per_ip(settings):
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app(settings.model_copy(update={"login_rate_limit": 20}))
    c = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    try:
        for i in range(20):
            assert _login(c, f"u{i}@x.com").status_code == 401
        r = _login(c, "u21@x.com")
        assert r.status_code == 429
        assert r.json()["error_code"] == "RATE_LIMITED"
    finally:
        app.state.engine.dispose()


def test_limiter_drops_empty_ip_entries(monkeypatch):
    import pytest

    from app.errors import DomainError
    from app.services.auth_service import LoginRateLimiter

    lim = LoginRateLimiter(limit=0, window_sec=10)
    lim._hits["9.9.9.9"].append(-1000.0)  # long outside the window
    with pytest.raises(DomainError):
        lim.check("9.9.9.9")
    assert "9.9.9.9" not in lim._hits


def test_credentials_length_limits(client):
    r = client.post("/auth/register", json={"email": "a" * 250 + "@x.com", "password": PW})
    assert r.status_code == 422
    r = client.post("/auth/register", json={"email": "a@x.com", "password": "p" * 257})
    assert r.status_code == 422


def test_http_exception_401_is_flat_not_authenticated(client):
    from starlette.exceptions import HTTPException

    @client.app.get("/_raise401")
    def _r():
        raise HTTPException(401, "nope")

    r = client.get("/_raise401")
    assert r.status_code == 401
    assert r.json()["error_code"] == "NOT_AUTHENTICATED"


def test_http_exception_418_maps_to_generic_code(client):
    from starlette.exceptions import HTTPException

    @client.app.get("/_raise418")
    def _r():
        raise HTTPException(418, "teapot")

    r = client.get("/_raise418")
    assert r.status_code == 418
    assert r.json()["error_code"] == "HTTP_418"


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
    r = parent_client.post("/children", json={"name": "Kid", "birth_year": 2015})
    assert r.status_code == 403
    assert r.json()["error_code"] == "CSRF_FAILED"


def test_options_is_not_csrf_exempt():
    from app.security.rbac import SAFE_METHODS

    assert SAFE_METHODS == {"GET", "HEAD"}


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


def test_session_expires_after_12h(parent_client, frozen_now):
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


def test_limiter_sweeps_stale_ips(monkeypatch):
    from app.services import auth_service
    from app.services.auth_service import LoginRateLimiter

    t = {"v": 100.0}
    monkeypatch.setattr(auth_service.time, "monotonic", lambda: t["v"])
    lim = LoginRateLimiter(limit=1000, window_sec=10)
    for i in range(10):
        lim.check(f"10.0.0.{i}")
    t["v"] = 500.0
    for _ in range(LoginRateLimiter.SWEEP_EVERY):
        lim.check("1.1.1.1")
    assert list(lim._hits) == ["1.1.1.1"]


def test_register_rate_limit_per_ip(settings):
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app(settings.model_copy(update={"login_rate_limit": 3}))
    c = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    try:
        for i in range(3):
            assert c.post("/auth/register", json={"email": f"r{i}@x.com", "password": PW}).status_code == 201
        r = c.post("/auth/register", json={"email": "r9@x.com", "password": PW})
        assert r.status_code == 429 and r.json()["error_code"] == "RATE_LIMITED"
    finally:
        app.state.engine.dispose()
