import pytest
from sqlalchemy.exc import IntegrityError

from app.models import Child, Device, Event, Parent, Policy


def _parent(db, email="p@example.com"):
    p = Parent(email=email, password_hash="x")
    db.add(p)
    db.flush()
    return p


def _child(db, parent, name="kid"):
    c = Child(parent_id=parent.id, name=name, birth_year=2016)
    db.add(c)
    db.flush()
    return c


def _device(db, child, name="pc"):
    d = Device(child_id=child.id, name=name, fingerprint_hash="fp-" + name)
    db.add(d)
    db.flush()
    return d


def test_parent_child_device_chain(db):
    p = _parent(db)
    c1 = _child(db, p, "a")
    _child(db, p, "b")
    _device(db, c1, "d1")
    _device(db, c1, "d2")
    db.commit()
    db.refresh(p)
    db.refresh(c1)
    assert len(p.children) == 2
    assert len(c1.devices) == 2
    assert p.created_at is not None


def test_event_idempotency_unique(db):
    p = _parent(db)
    c = _child(db, p)
    d = _device(db, c)
    for _ in range(2):
        db.add(Event(device_id=d.id, child_id=c.id, ts=d.enrolled_at, type="app_launch",
                     subject="x", idempotency_key="k1"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_policy_version_unique_per_child(db):
    p = _parent(db)
    c1 = _child(db, p, "a")
    c2 = _child(db, p, "b")
    db.add(Policy(child_id=c1.id, version=1, rules_json="{}", signature="ab"))
    db.add(Policy(child_id=c2.id, version=1, rules_json="{}", signature="ab"))
    db.flush()
    db.add(Policy(child_id=c1.id, version=1, rules_json="{}", signature="cd"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_parent_email_unique(db):
    _parent(db, "dup@example.com")
    db.add(Parent(email="dup@example.com", password_hash="y"))
    with pytest.raises(IntegrityError):
        db.flush()


def test_all_tables_created(client):
    from app.models import Base
    assert set(Base.metadata.tables) == {
        "parents", "children", "devices", "pairing_codes", "device_tokens",
        "policies", "events", "commands", "child_requests", "audit_logs", "login_sessions",
    }
