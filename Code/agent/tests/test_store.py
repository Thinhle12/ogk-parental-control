from datetime import date, datetime, timedelta, timezone

import pytest
from app.schemas.events import EventIn
from ogk_shared.enums import EventType

from ogk_agent.core.clock import ClockAnchor
from ogk_agent.core.usage import AppSession, EventDraft
from ogk_agent.store import repo
from ogk_agent.store.repo import Device, Store, StoredPolicy

UTC = timezone.utc
D = date(2026, 12, 7)


def _store(tmp_path):
    return Store(tmp_path / "agent.db")


def _draft(type_=EventType.app_start, ts=None, subject="chrome.exe", dur=None):
    return EventDraft(type_, ts or datetime.now(UTC), subject, dur)


def _device():
    return Device(
        server_url="https://s", ca_path=None, device_id=7, child_id=3,
        access_token="a", refresh_token="r",
        access_expires_at=datetime(2026, 12, 7, tzinfo=UTC),
        server_pubkey_b64="pk", enrolled_at=datetime(2026, 12, 1, tzinfo=UTC),
        state="enrolled", windows_user="kid",
    )


def test_usage_survives_reopen(tmp_path):
    s = _store(tmp_path)
    assert s.get_usage(D).used_sec == 0.0
    s.add_used(D, 120.5)
    s2 = _store(tmp_path)
    u = s2.get_usage(D)
    assert u.used_sec == 120.5 and u.bonus_sec == 0 and u.override_until is None


def test_enqueue_assigns_unique_keys(tmp_path):
    s = _store(tmp_path)
    d = _draft(ts=datetime(2026, 12, 7, tzinfo=UTC))
    s.enqueue(d, 7, None)
    s.enqueue(d, 7, None)
    evs = s.peek_events()
    assert len(evs) == 2
    assert evs[0].idempotency_key != evs[1].idempotency_key
    assert all(len(e.idempotency_key) == 64 for e in evs)


def test_trim_drops_oldest_app_start_first(tmp_path, monkeypatch):
    monkeypatch.setattr(repo, "MAX_QUEUE_EVENTS", 3)
    s = _store(tmp_path)
    now = datetime.now(UTC)
    s.enqueue(_draft(EventType.app_start, now, "a"), 7, None)
    s.enqueue(_draft(EventType.app_stop, now, "a", 5), 7, None)
    s.enqueue(_draft(EventType.app_start, now, "b"), 7, None)
    s.enqueue(_draft(EventType.locked, now, "quota"), 7, None)
    s.enqueue(_draft(EventType.app_start, now, "c"), 7, None)
    s.trim_queue(now)
    left = [(e.type, e.subject) for e in s.peek_events()]
    assert left == [
        (EventType.app_stop, "a"), (EventType.locked, "quota"), (EventType.app_start, "c"),
    ]
    monkeypatch.setattr(repo, "MAX_QUEUE_EVENTS", 1)
    s.trim_queue(now)
    assert [e.type for e in s.peek_events()] == [EventType.locked]
    # no app_start left -> oldest of any type goes
    s.enqueue(_draft(EventType.quota_warning, now, "5m"), 7, None)
    s.trim_queue(now)
    assert [e.type for e in s.peek_events()] == [EventType.quota_warning]


def test_trim_drops_older_than_30_days(tmp_path):
    s = _store(tmp_path)
    now = datetime(2026, 12, 7, tzinfo=UTC)
    s.enqueue(_draft(EventType.locked, now - timedelta(days=31), "quota"), 7, None)
    s.enqueue(_draft(EventType.locked, now - timedelta(days=1), "quota"), 7, None)
    s.trim_queue(now)
    assert len(s.peek_events()) == 1


def test_mark_command_applied_once(tmp_path):
    s = _store(tmp_path)
    assert not s.command_applied("c1")
    assert s.mark_command_applied("c1") is True
    assert s.mark_command_applied("c1") is False
    assert s.command_applied("c1")


def test_erase_cache_keeps_usage(tmp_path):
    s = _store(tmp_path)
    s.add_used(D, 10)
    s.enqueue(_draft(), 7, None)
    s.set_app_session(AppSession("x.exe", datetime.now(UTC), 3.0))
    s.erase_cache()
    assert s.peek_events() == []
    assert s.get_app_session() is None
    assert s.get_usage(D).used_sec == 10


def test_policy_keeps_two_versions(tmp_path):
    s = _store(tmp_path)
    assert s.get_policy() is None
    for v in (1, 2, 3):
        s.save_policy(StoredPolicy(policy_id=v * 10, version=v, rules_json="{}", signature="sig"))
    assert s.get_policy().version == 3
    n = s._conn().execute("SELECT COUNT(*) FROM policy").fetchone()[0]
    assert n == 2


def test_to_api_matches_server_schema(tmp_path):
    s = _store(tmp_path)
    s.enqueue(_draft(EventType.app_stop, datetime(2026, 12, 7, 1, tzinfo=UTC), "a.exe", 30), 7, 5)
    qe = s.peek_events()[0]
    api = qe.to_api()
    assert set(api) == {"idempotency_key", "ts", "type", "subject", "duration_sec", "policy_id"}
    assert api["ts"].endswith("+00:00")
    ev = EventIn(**api)
    assert ev.duration_sec == 30 and ev.policy_id == 5


def test_device_anchor_state_warnings_bonus(tmp_path):
    s = _store(tmp_path)
    assert s.get_device() is None
    s.save_device(_device())
    exp = datetime(2027, 1, 1, tzinfo=UTC)
    s.update_tokens("A2", "R2", exp)
    s.set_device_state("revoked")
    d = s.get_device()
    assert (d.access_token, d.refresh_token, d.access_expires_at, d.state) == ("A2", "R2", exp, "revoked")
    assert d.device_id == 7 and d.ca_path is None and d.windows_user == "kid"

    s.add_bonus(D, 600)
    s.add_bonus(D, 60)
    until = datetime(2026, 12, 8, tzinfo=UTC)
    s.set_override(D, until)
    u = s.get_usage(D)
    assert u.bonus_sec == 660 and u.override_until == until
    s.set_override(D, None)
    assert s.get_usage(D).override_until is None

    s.add_warning(D, 5)
    s.add_warning(D, 5)
    assert s.load_warnings(D) == {(D, 5)}
    assert s.load_warnings(date(2026, 12, 8)) == set()

    assert s.get_anchor() is None
    a = ClockAnchor(datetime(2026, 12, 7, tzinfo=UTC), 12.5, "boot", datetime(2026, 12, 7, 0, 1, tzinfo=UTC))
    s.save_anchor(a)
    s.save_anchor(a)
    assert s.get_anchor() == a

    assert s.get_state("k", "dflt") == "dflt"
    s.set_state("k", "v")
    assert s.get_state("k") == "v"

    s.delete_events([e.seq for e in s.peek_events()])
