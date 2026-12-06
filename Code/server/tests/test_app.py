from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import text

from app import clock
from app.errors import DomainError


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_domain_error_format(client):
    def boom():
        raise DomainError(409, "X_CONFLICT", "msg")

    client.app.add_api_route("/_t/domain", boom)
    r = client.get("/_t/domain")
    assert r.status_code == 409 and r.json() == {"error_code": "X_CONFLICT", "message": "msg"}


def test_unhandled_error_hides_traceback(client):
    def boom():
        raise RuntimeError("secret")

    client.app.add_api_route("/_t/crash", boom)
    r = client.get("/_t/crash")
    assert r.status_code == 500
    assert r.json() == {"error_code": "INTERNAL_ERROR", "message": "Internal server error"}
    assert "secret" not in r.text


def test_validation_error_format(client):
    class Body(BaseModel):
        n: int

    def handler(body: Body):
        return {}

    client.app.add_api_route("/_t/val", handler, methods=["POST"])
    r = client.post("/_t/val", json={"n": "abc"})
    assert r.status_code == 422 and r.json()["error_code"] == "VALIDATION_ERROR"
    assert isinstance(r.json()["message"], str)


def test_sqlite_wal_and_fk(db):
    assert db.execute(text("PRAGMA journal_mode")).scalar() == "wal"
    assert db.execute(text("PRAGMA foreign_keys")).scalar() == 1


def test_frozen_now(frozen_now):
    assert clock.utcnow() == datetime(2026, 1, 1, 12, 0, 0)
    frozen_now.advance(hours=1)
    assert clock.utcnow() == datetime(2026, 1, 1, 13, 0, 0)


def test_utcnow_naive():
    assert clock.utcnow().tzinfo is None


def test_db_locked_maps_to_503_db_busy(client):
    from sqlalchemy.exc import OperationalError

    @client.app.get("/_locked")
    def _locked():
        raise OperationalError("UPDATE x", {}, Exception("database is locked"))

    r = client.get("/_locked")
    assert r.status_code == 503 and r.json() == {"error_code": "DB_BUSY", "message": "Database busy, retry"}
