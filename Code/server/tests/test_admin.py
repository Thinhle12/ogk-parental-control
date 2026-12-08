from app.config import Settings
from tests.conftest import PARENT_PASSWORD


def _admin_settings(settings):
    return settings.model_copy(update={"admin_emails": "boss@example.com, other@example.com"})


def test_default_role_is_parent_and_cannot_use_admin_api(parent_client):
    assert parent_client.get("/admin/accounts").status_code == 403


def test_admin_api_requires_login(client):
    assert client.get("/admin/accounts").status_code == 401


def test_only_configured_emails_become_admin(settings):
    from fastapi.testclient import TestClient
    from app.main import create_app

    app = create_app(_admin_settings(settings))
    c = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)

    def login(email):
        assert c.post("/auth/register", json={"email": email, "password": PARENT_PASSWORD}).status_code == 201
        assert c.post("/auth/login", json={"email": email, "password": PARENT_PASSWORD}).status_code == 200
        c.headers["X-CSRF-Token"] = c.cookies.get("csrf_token")

    login("Boss@Example.com")
    r = c.get("/admin/accounts")
    assert r.status_code == 200
    rows = {a["email"]: a for a in r.json()}
    assert rows["boss@example.com"]["role"] == "admin"
    c.post("/auth/logout")
    c.cookies.clear()
    login("kid.parent@example.com")
    assert c.get("/admin/accounts").status_code == 403
    app.state.engine.dispose()


def test_admin_list_has_no_child_data_and_unlock_works(settings):
    from fastapi.testclient import TestClient
    from app.main import create_app

    app = create_app(_admin_settings(settings))
    c = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    for email in ("other@example.com", "victim@example.com"):
        assert c.post("/auth/register", json={"email": email, "password": PARENT_PASSWORD}).status_code == 201
    for _ in range(5):
        c.post("/auth/login", json={"email": "victim@example.com", "password": "wrong-password-1"})
    assert c.post("/auth/login", json={"email": "victim@example.com", "password": PARENT_PASSWORD}).status_code in (401, 423, 429)
    assert c.post("/auth/login", json={"email": "other@example.com", "password": PARENT_PASSWORD}).status_code == 200
    c.headers["X-CSRF-Token"] = c.cookies.get("csrf_token")
    rows = {a["email"]: a for a in c.get("/admin/accounts").json()}
    assert set(rows["victim@example.com"]) == {"id", "email", "role", "locked", "children", "created_at"}
    assert rows["victim@example.com"]["locked"] is True
    r = c.post(f"/admin/accounts/{rows['victim@example.com']['id']}/unlock")
    assert r.status_code == 204
    assert {a["email"]: a for a in c.get("/admin/accounts").json()}["victim@example.com"]["locked"] is False
    assert c.post("/admin/accounts/99999/unlock").status_code == 404
    app.state.engine.dispose()


def test_unlock_needs_csrf(settings):
    from fastapi.testclient import TestClient
    from app.main import create_app

    app = create_app(_admin_settings(settings))
    c = TestClient(app, base_url="https://testserver", raise_server_exceptions=False)
    c.post("/auth/register", json={"email": "boss@example.com", "password": PARENT_PASSWORD})
    c.post("/auth/login", json={"email": "boss@example.com", "password": PARENT_PASSWORD})
    assert c.post("/admin/accounts/1/unlock").status_code == 403
    app.state.engine.dispose()


def test_existing_database_without_role_column_is_upgraded(tmp_path, settings):
    import sqlalchemy as sa
    from fastapi.testclient import TestClient
    from app.main import create_app

    db = tmp_path / "old.db"
    eng = sa.create_engine(f"sqlite:///{db}")
    with eng.begin() as c:
        c.execute(sa.text("CREATE TABLE parents (id INTEGER PRIMARY KEY, email VARCHAR(255) UNIQUE, password_hash VARCHAR(255),"
                          " failed_login_count INTEGER DEFAULT 0, locked_until DATETIME, created_at DATETIME)"))
        c.execute(sa.text("INSERT INTO parents (id, email, password_hash) VALUES (1, 'old@example.com', 'x')"))
    eng.dispose()
    app = create_app(settings.model_copy(update={"database_url": f"sqlite:///{db}"}))
    with TestClient(app, base_url="https://testserver"):
        with app.state.engine.connect() as c:
            assert c.execute(sa.text("SELECT role FROM parents WHERE id=1")).scalar() == "parent"
    app.state.engine.dispose()
