import threading
from datetime import date, datetime, time, timedelta, timezone

import pytest
from app import clock as server_clock
from conftest import FakeClock

from ogk_agent.core.clock import LOCAL_TZ, TrustedClock
from ogk_agent.core.usage import EventDraft
from ogk_agent.net.client import ApiClient, NetworkError, PendingCommand, claim
from ogk_agent.net.sync import Syncer, apply_command, process_command
from ogk_agent.store.repo import Device, Store
from ogk_shared.enums import EventType
from server_fixtures import default_rules


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "agent.db")


@pytest.fixture
def enrolled(server, parent, store):
    res = claim(server, parent.new_pairing_code(), "fp-1", "PC")
    store.save_device(Device(
        "https://testserver", None, res.device_id, res.child_id, res.access_token, res.refresh_token,
        res.access_expires_at, res.server_public_key, datetime.now(timezone.utc), "active", "kid",
    ))
    return res


@pytest.fixture
def tclock():
    return TrustedClock(FakeClock(datetime.now(timezone.utc)), "boot", None)


@pytest.fixture
def api(server, enrolled, store):
    return ApiClient(server, store)


@pytest.fixture
def syncer(api, store, tclock):
    return Syncer(api, store, tclock, lambda: "ok")


def _draft(subject, tclock):
    return EventDraft(EventType.locked, tclock.now(), subject)


def test_first_sync_downloads_and_pins_policy(syncer, store, post_policy, tclock, api):
    api.last_server_time = datetime(2030, 1, 1, tzinfo=timezone.utc)
    post_policy(default_rules())
    out = syncer.run_once()
    assert out.ok and out.policy_updated
    assert store.get_policy().version == 1
    assert store.get_state("last_successful_sync_at")
    assert tclock.has_server_sync and tclock.now().year == 2030
    assert syncer.run_once().policy_updated is False


def test_no_policy_on_server_is_ok(syncer, store):
    out = syncer.run_once()
    assert out.ok and not out.policy_updated and store.get_policy() is None


def test_tampered_policy_kept_old(server, syncer, store, post_policy, api):
    post_policy(default_rules())
    syncer.run_once()
    post_policy(default_rules(safe_search_enforced=False))
    from app.models.policy import Policy

    with server.app.state.SessionLocal() as db:
        p = db.query(Policy).filter_by(version=2).one()
        p.signature = "00" * 64
        db.commit()
    seen = []
    real = api.heartbeat
    api.heartbeat = lambda v, u, s: (seen.append(s), real(v, u, s))[1]
    out = syncer.run_once()
    assert out.ok and not out.policy_updated
    assert store.get_policy().version == 1
    assert store.get_state("last_status") == "policy_rejected"
    syncer.run_once()
    assert seen[1] == "policy_rejected"


def test_last_status_cleared_after_sent(syncer, store, api):
    store.set_state("last_status", "policy_rejected")
    seen = []
    real = api.heartbeat
    api.heartbeat = lambda v, u, s: (seen.append(s), real(v, u, s))[1]
    syncer.run_once()
    syncer.run_once()
    assert seen == ["policy_rejected", "ok"]
    assert store.get_state("last_status") == ""


def test_lock_now_and_extend_applied(syncer, store, parent, enrolled, tclock):
    parent.command(enrolled.device_id, "extend_minutes", {"minutes": 15})
    parent.command(enrolled.device_id, "lock_now")
    assert syncer.run_once().ok
    assert store.get_state("remote_lock") == "1"
    assert store.get_usage(tclock.local_now().date()).bonus_sec == 900
    assert store.peek_events() == []


def test_apply_command_events(store, tclock):
    now = tclock.local_now()
    evs = apply_command(store, PendingCommand(1, "extend_minutes", {"minutes": 15}), now)
    assert [(e.type, e.subject) for e in evs] == [(EventType.override_granted, "extend:15")]
    # The engine's LOCKED transition is the one canonical `locked` event (I4).
    assert apply_command(store, PendingCommand(2, "lock_now", {}), now) == []
    assert store.get_state("remote_lock") == "1"
    assert apply_command(store, PendingCommand(3, "erase_cache", {}), now) == []
    assert apply_command(store, PendingCommand(4, "weird", {}), now) == []


def test_unlock_sets_override_until_midnight(store, tclock):
    now = tclock.local_now()
    store.set_state("remote_lock", "1")
    evs = apply_command(store, PendingCommand(1, "unlock", {}), now)
    assert [(e.type, e.subject) for e in evs] == [(EventType.override_granted, "unlock")]
    assert store.get_state("remote_lock") == "0"
    until = store.get_usage(now.date()).override_until
    assert until == datetime.combine(now.date() + timedelta(days=1), time(0), tzinfo=LOCAL_TZ)


def test_lock_now_clears_override(store, tclock):
    now = tclock.local_now()
    apply_command(store, PendingCommand(1, "unlock", {}), now)
    apply_command(store, PendingCommand(2, "lock_now", {}), now)
    assert store.get_usage(now.date()).override_until is None


def test_duplicate_command_applied_once(syncer, store, api, tclock, monkeypatch):
    cmd = PendingCommand(7, "extend_minutes", {"minutes": 10})
    acks = []
    from ogk_agent.net.client import HeartbeatResult

    monkeypatch.setattr(api, "heartbeat", lambda v, u, s: HeartbeatResult(False, [cmd]))
    monkeypatch.setattr(api, "ack", lambda cid: acks.append(cid))
    syncer.run_once()
    syncer.run_once()
    assert store.get_usage(tclock.local_now().date()).bonus_sec == 600
    assert acks == [7, 7]


def test_ack_failure_does_not_stop_processing(syncer, store, api, tclock, monkeypatch):
    from ogk_agent.net.client import HeartbeatResult

    cmds = [PendingCommand(1, "extend_minutes", {"minutes": 1}), PendingCommand(2, "extend_minutes", {"minutes": 1})]
    monkeypatch.setattr(api, "heartbeat", lambda v, u, s: HeartbeatResult(False, cmds))
    calls = []

    def bad(cid):
        calls.append(cid)
        raise NetworkError("x")

    monkeypatch.setattr(api, "ack", bad)
    syncer.run_once()
    assert calls == [1, 2]
    assert store.get_usage(tclock.local_now().date()).bonus_sec == 120


def test_ack_api_error_does_not_stop_processing(syncer, store, api, tclock, monkeypatch):
    # M2
    from ogk_agent.net.client import ApiError, HeartbeatResult

    cmds = [PendingCommand(1, "extend_minutes", {"minutes": 1}), PendingCommand(2, "extend_minutes", {"minutes": 1})]
    monkeypatch.setattr(api, "heartbeat", lambda v, u, s: HeartbeatResult(False, cmds))
    calls = []

    def bad(cid):
        calls.append(cid)
        raise ApiError(404, "not_found")

    monkeypatch.setattr(api, "ack", bad)
    assert syncer.run_once().ok
    assert calls == [1, 2]
    assert store.get_usage(tclock.local_now().date()).bonus_sec == 120


@pytest.mark.parametrize("payload",[{}, {"minutes": "15"}, {"minutes": 0}, {"minutes": -5}, {"minutes": True}, None])
def test_extend_invalid_payload_ignored(store, tclock, payload):
    now = tclock.local_now()
    assert apply_command(store, PendingCommand(1, "extend_minutes", payload), now) == []
    assert store.get_usage(now.date()).bonus_sec == 0


def test_commands_applied_even_if_policy_fetch_fails(syncer, store, api, tclock, monkeypatch):
    from ogk_agent.net.client import HeartbeatResult

    monkeypatch.setattr(api, "heartbeat", lambda v, u, s: HeartbeatResult(True, [PendingCommand(1, "extend_minutes", {"minutes": 5})]))

    def down():
        raise NetworkError("x")

    monkeypatch.setattr(api, "get_policy", down)
    monkeypatch.setattr(api, "ack", lambda cid: None)
    out = syncer.run_once()
    assert not out.ok
    assert store.get_usage(tclock.local_now().date()).bonus_sec == 300


def test_apply_crash_does_not_skip_rest(syncer, store, api, tclock, monkeypatch):
    from ogk_agent.net.client import HeartbeatResult
    import ogk_agent.net.sync as sync_mod

    cmds = [PendingCommand(1, "lock_now", {}), PendingCommand(2, "extend_minutes", {"minutes": 2})]
    monkeypatch.setattr(api, "heartbeat", lambda v, u, s: HeartbeatResult(False, cmds))
    acks = []
    monkeypatch.setattr(api, "ack", lambda cid: acks.append(cid))
    real = sync_mod.apply_command

    def boom(st, cmd, now):
        if cmd.id == 1:
            raise RuntimeError("boom")
        return real(st, cmd, now)

    monkeypatch.setattr(sync_mod, "apply_command", boom)
    assert syncer.run_once().ok
    assert acks == [2]  # M4: the crashed command is not acked (redelivered), the rest go on
    assert store.get_usage(tclock.local_now().date()).bonus_sec == 120


def test_erase_data_flow(syncer, store, parent, enrolled, tclock):
    d = tclock.local_now().date()
    store.add_used(d, 100)
    store.enqueue(_draft("quota", tclock), enrolled.device_id, None)
    r = parent.client.post(f"/children/{parent.child_id}/erase-data")
    assert r.status_code < 300
    syncer.run_once()
    assert store.peek_events() == []
    assert store.get_usage(d).used_sec == 100


def test_events_uploaded_and_deleted(syncer, store, enrolled, tclock):
    for s in ("quota", "schedule"):
        store.enqueue(_draft(s, tclock), enrolled.device_id, None)
    out = syncer.run_once()
    assert out.ok and out.events_sent == 2
    assert store.peek_events() == []


def test_bad_event_isolated_by_bisect(syncer, store, enrolled, tclock):
    for s in ("quota", "schedule", "a/b", "remote", "offline"):
        store.enqueue(_draft(s, tclock), enrolled.device_id, None)
    out = syncer.run_once()
    assert out.ok and out.events_sent == 4
    assert store.peek_events() == []


def test_network_down_keeps_queue(syncer, store, enrolled, tclock, api, monkeypatch):
    store.enqueue(_draft("quota", tclock), enrolled.device_id, None)

    def down(*a):
        raise NetworkError("down")

    monkeypatch.setattr(api, "post_events", down)
    out = syncer.run_once()
    assert not out.ok
    assert len(store.peek_events()) == 1
    monkeypatch.setattr(api, "heartbeat", down)
    assert not syncer.run_once().ok


def test_revoked_sets_state(syncer, store, parent, enrolled):
    parent.revoke(enrolled.device_id)
    out = syncer.run_once()
    assert out.revoked and not out.ok
    assert store.get_device().state == "revoked"


def test_unenrolled_sets_state(syncer, store, enrolled, monkeypatch):
    real = server_clock.utcnow
    monkeypatch.setattr(server_clock, "utcnow", lambda: real() + timedelta(days=31))
    out = syncer.run_once()
    assert out.unenrolled and not out.ok
    assert store.get_device().state == "unenrolled"


def test_process_command_dedups_by_id(store, enrolled, tclock):
    cmd = PendingCommand(31, "extend_minutes", {"minutes": 10})
    assert process_command(store, tclock, cmd) is True
    assert process_command(store, tclock, cmd) is False
    assert store.get_usage(tclock.local_now().date()).bonus_sec == 600
    assert [e.subject for e in store.peek_events()] == ["extend:10"]


def test_process_command_two_threads_same_id_applied_once(store, enrolled, tclock):
    # The heartbeat (sync thread) and the WebSocket (realtime thread) can deliver the same command.
    cmd = PendingCommand(32, "extend_minutes", {"minutes": 5})
    barrier = threading.Barrier(8)
    results = []

    def deliver():
        barrier.wait()
        results.append(process_command(store, tclock, cmd))

    threads = [threading.Thread(target=deliver) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert sorted(results) == [False] * 7 + [True]
    assert store.get_usage(tclock.local_now().date()).bonus_sec == 300
    assert [e.subject for e in store.peek_events()] == ["extend:5"]


def test_failed_apply_not_acked_then_redelivery_applies(syncer, store, api, tclock, monkeypatch):
    """M4: apply raising un-marks the command and skips the ack; the next heartbeat applies it."""
    import ogk_agent.net.sync as sync_mod
    from ogk_agent.net.client import HeartbeatResult

    cmds = [PendingCommand(41, "extend_minutes", {"minutes": 3}),
            PendingCommand(42, "extend_minutes", {"minutes": 1})]
    monkeypatch.setattr(api, "heartbeat", lambda v, u, s: HeartbeatResult(False, cmds))
    acked = []
    monkeypatch.setattr(api, "ack", lambda cid: acked.append(cid))
    real = sync_mod.apply_command
    fail = {41}

    def flaky(st, c, now):
        if c.id in fail:
            fail.discard(c.id)
            raise RuntimeError("disk full")
        return real(st, c, now)

    monkeypatch.setattr(sync_mod, "apply_command", flaky)
    syncer.run_once()
    assert acked == [42]  # 41 failed: not acked, so the server redelivers it
    assert not store.command_applied("41")
    assert store.get_usage(tclock.local_now().date()).bonus_sec == 60
    syncer.run_once()  # redelivery (both again: 42 is a duplicate, acked, not re-applied)
    assert acked == [42, 41, 42]
    assert store.command_applied("41")
    assert store.get_usage(tclock.local_now().date()).bonus_sec == 240


def test_process_command_raises_when_apply_fails(store, enrolled, tclock, monkeypatch):
    import ogk_agent.net.sync as sync_mod

    def boom(st, c, now):
        raise RuntimeError("disk full")

    monkeypatch.setattr(sync_mod, "apply_command", boom)
    cmd = PendingCommand(43, "lock_now", {})
    with pytest.raises(RuntimeError):
        process_command(store, tclock, cmd)
    assert not store.command_applied("43")


def test_process_command_race_with_failing_apply_never_loses_command(store, enrolled, tclock, monkeypatch):
    """M4: while one thread's apply is failing, a racing duplicate must not report 'already
    applied' (it would be acked and lost); it waits, then applies the command itself."""
    import ogk_agent.net.sync as sync_mod
    real = sync_mod.apply_command
    entered, release = threading.Event(), threading.Event()
    calls = []

    def slow_fail_once(st, c, now):
        calls.append(c.id)
        if len(calls) == 1:
            entered.set()
            release.wait(5)
            raise RuntimeError("disk full")
        return real(st, c, now)

    monkeypatch.setattr(sync_mod, "apply_command", slow_fail_once)
    cmd = PendingCommand(44, "extend_minutes", {"minutes": 2})
    results = []

    def deliver():
        try:
            results.append(process_command(store, tclock, cmd))
        except RuntimeError:
            results.append("raised")

    a = threading.Thread(target=deliver)
    a.start()
    assert entered.wait(5)
    b = threading.Thread(target=deliver)
    b.start()
    b.join(0.2)
    release.set()
    a.join(5)
    b.join(5)
    assert results == ["raised", True]
    assert store.get_usage(tclock.local_now().date()).bonus_sec == 120


def test_cancel_unlock_returns_to_the_policy(store, tclock):
    now = tclock.local_now()
    apply_command(store, PendingCommand(1, "unlock", {}), now)
    apply_command(store, PendingCommand(5, "extend_minutes", {"minutes": 15}), now)
    assert store.get_usage(now.date()).bonus_sec == 900
    assert apply_command(store, PendingCommand(2, "cancel_unlock", {}), now) == []
    assert store.get_usage(now.date()).override_until is None
    assert store.get_usage(now.date()).bonus_sec == 0
    assert store.get_state("remote_lock") == "0"
    store.set_state("remote_lock", "1")
    apply_command(store, PendingCommand(3, "cancel_unlock", {}), now)
    assert store.get_state("remote_lock") == "0"


def test_no_tray_icon_uploads_no_events_but_the_heartbeat_reports_it(server, store, parent, enrolled, tclock, api):
    status = ["tray_unavailable"]
    s = Syncer(api, store, tclock, lambda: status[0])
    store.enqueue(_draft("quota", tclock), enrolled.device_id, None)
    seen = []
    real = api.heartbeat
    api.heartbeat = lambda v, u, st: (seen.append(st), real(v, u, st))[1]
    out = s.run_once()
    assert out.ok and out.events_sent == 0 and len(store.peek_events()) == 1  # kept, not sent
    assert seen == ["tray_unavailable"]  # the parent still learns why monitoring stopped
    status[0] = "ok"
    assert s.run_once().events_sent == 1 and store.peek_events() == []
