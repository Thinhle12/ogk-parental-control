import pytest
from sqlalchemy import select

from app.models import Event, Policy
from tests.test_policy import make_rules, post_policy


@pytest.fixture
def dev(enrolled_device, device_client):
    return device_client(enrolled_device[1])


def ev(i=1, **kw):
    e = {
        "idempotency_key": f"key-{i:08d}",
        "ts": "2026-12-06T10:00:00+00:00",
        "type": "app_start",
        "subject": "chrome.exe",
        "duration_sec": 30,
    }
    e.update(kw)
    return e


def post(c, events):
    return c.post("/events", json={"events": events})


def test_batch_insert(dev):
    r = post(dev, [ev(1), ev(2), ev(3)])
    assert r.status_code == 200
    assert r.json() == {"accepted": 3, "duplicates": 0}


def test_resend_same_batch_is_noop(dev, db):
    batch = [ev(1), ev(2), ev(3)]
    post(dev, batch)
    r = post(dev, batch)
    assert r.status_code == 200 and r.json() == {"accepted": 0, "duplicates": 3}
    assert len(db.scalars(select(Event)).all()) == 3


def test_duplicate_key_within_same_batch(dev, db):
    r = post(dev, [ev(1), ev(1)])
    assert r.status_code == 200 and r.json() == {"accepted": 1, "duplicates": 1}
    assert len(db.scalars(select(Event)).all()) == 1


def test_extra_fields_rejected(dev):
    r = post(dev, [ev(1, url="http://x.com")])
    assert r.status_code == 422 and r.json()["error_code"] == "VALIDATION_ERROR"
    assert post(dev, [ev(2, device_id=5)]).status_code == 422


def test_naive_ts_rejected(dev):
    assert post(dev, [ev(1, ts="2026-12-06T10:00:00")]).status_code == 422


def test_aware_ts_stored_as_naive_utc(dev, db):
    post(dev, [ev(1, ts="2026-12-06T17:00:00+07:00")])
    row = db.scalars(select(Event)).one()
    assert row.ts.isoformat() == "2026-12-06T10:00:00" and row.ts.tzinfo is None


def test_child_id_taken_from_token(dev, db, enrolled_device, child):
    post(dev, [ev(1)])
    row = db.scalars(select(Event)).one()
    assert row.child_id == child and row.device_id == enrolled_device[0]


def test_batch_over_500_rejected(dev):
    assert post(dev, [ev(i) for i in range(501)]).status_code == 422
    assert post(dev, []).status_code == 422


def test_requires_device_auth(client):
    assert client.post("/events", json={"events": [ev(1)]}).status_code == 401


def test_policy_id_of_own_child_kept_foreign_dropped(parent_client, child, dev, db):
    post_policy(parent_client, child, make_rules())
    pid = db.scalars(select(Policy.id)).first()
    other = parent_client.post("/children", json={"name": "Bo", "birth_year": 2016}).json()["id"]
    post_policy(parent_client, other, make_rules())
    foreign = db.scalars(select(Policy.id).where(Policy.child_id == other)).first()
    post(dev, [ev(1, policy_id=pid), ev(2, policy_id=foreign), ev(3, policy_id=99999)])
    rows = {e.idempotency_key: e.policy_id for e in db.scalars(select(Event))}
    assert rows == {"key-00000001": pid, "key-00000002": None, "key-00000003": None}


def test_validation_bounds(dev):
    assert post(dev, [ev(1, duration_sec=-1)]).status_code == 422
    assert post(dev, [ev(1, duration_sec=86401)]).status_code == 422
    assert post(dev, [ev(1, idempotency_key="short")]).status_code == 422
    assert post(dev, [ev(1, subject="")]).status_code == 422
    assert post(dev, [ev(1, type="bogus")]).status_code == 422
    assert post(dev, [ev(1, duration_sec=None)]).status_code == 200


def test_idempotency_key_length_boundary(dev, db):
    k = "k" * 128
    assert post(dev, [ev(1, idempotency_key=k)]).json() == {"accepted": 1, "duplicates": 0}
    assert db.scalars(select(Event.idempotency_key)).one() == k
    assert post(dev, [ev(2, idempotency_key="k" * 129)]).status_code == 422


@pytest.mark.parametrize("subject", ["https://x.com/a", "a.com/path", "a.com?q=1", "a.com#f", "x://y", "a\tb", "a\nb"])
def test_subject_with_url_or_control_chars_rejected(dev, subject):
    assert post(dev, [ev(1, subject=subject)]).status_code == 422


def test_subject_with_spaces_accepted(dev):
    assert post(dev, [ev(1, subject="My App.exe")]).status_code == 200


def test_ts_too_far_in_future_rejected(dev, frozen_now):
    assert post(dev, [ev(1, ts="2026-01-02T12:00:00+00:00")]).status_code == 200  # exactly +1 day
    assert post(dev, [ev(2, ts="2026-01-02T12:00:01+00:00")]).status_code == 422
