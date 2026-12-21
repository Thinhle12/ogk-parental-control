import json
from datetime import date, datetime, timedelta, timezone

from ogk_shared.enums import EventType
from ogk_shared.policy_schema import DailyQuota, PolicyRules

from ogk_agent.core.clock import LOCAL_TZ, TrustedClock
from ogk_agent.core.enforcer import LockReason, Mode
from ogk_agent.service.engine import AgentEngine, SessionInfo
from ogk_agent.store.repo import Device, Store, StoredPolicy
from conftest import FakeClock

UTC = timezone.utc
MON = date(2026, 12, 7)  # a Monday
TUE = date(2026, 12, 8)
SID = 3


def local(d, h, mi=0, s=0):
    return datetime(d.year, d.month, d.day, h, mi, s, tzinfo=LOCAL_TZ)


def _rules(weekday=1440):
    return PolicyRules(
        daily_quota=DailyQuota(weekday_minutes=weekday, weekend_minutes=1440),
        weekly_schedule=[[True] * 48 for _ in range(7)],
        app_rules=[],
        domain_rules=[],
        offline_fallback="fail_open",
        offline_fallback_after_days=3,
    )


def _device():
    return Device(
        server_url="https://s", ca_path=None, device_id=7, child_id=3,
        access_token="a", refresh_token="r",
        access_expires_at=datetime(2026, 12, 7, tzinfo=UTC),
        server_pubkey_b64="pk", enrolled_at=datetime(2026, 12, 1, tzinfo=UTC),
        state="enrolled", windows_user="kid",
    )


class FakeSessions:
    def __init__(self, info=SessionInfo(SID, False)):
        self.info = info
        self.launches: list[int] = []
        self.disconnects: list[int] = []

    def child_session(self):
        return self.info

    def launch_helper(self, session_id):
        self.launches.append(session_id)

    def disconnect(self, session_id):
        self.disconnects.append(session_id)


class FakeLink:
    def __init__(self, clock):
        self.clock = clock
        self.sent: list[dict] = []
        self.hello_received_at = None
        self.hello_session_id = None
        self.lock_ack_at = None
        self._report = None
        self.live = False  # when True, refreshes its report every tick
        self.idle = 0
        self.fg = "chrome.exe"

    def send(self, msg: bytes) -> None:
        assert msg.endswith(b"\n")
        self.sent.append(json.loads(msg))

    def latest_report(self):
        return self._report

    def connect(self, idle=0, fg="chrome.exe", sid=SID):
        self.hello_received_at = self.clock.monotonic()
        self.hello_session_id = sid
        self.idle, self.fg, self.live = idle, fg, True
        self.refresh()

    def refresh(self):
        self._report = (self.idle, self.fg, self.clock.monotonic())

    def of(self, typ):
        return [m for m in self.sent if m["type"] == typ]


class Env:
    def __init__(self, tmp_path, start=None, quota=1440, policy=True, hello=True,
                 store=None, clock=None, sessions=None):
        self.clock = clock or FakeClock((start or local(MON, 10)).astimezone(UTC))
        self.store = store or Store(tmp_path / "agent.db")
        if store is None:
            self.store.save_device(_device())
            if policy:
                self.store.save_policy(
                    StoredPolicy(5, 1, _rules(quota).model_dump_json(), "sig")
                )
        self.tclock = TrustedClock(self.clock, "boot", self.store.get_anchor())
        self.sessions = sessions or FakeSessions()
        self.link = FakeLink(self.clock)
        if hello:
            self.link.connect()
        self.engine = AgentEngine(self.store, self.tclock, self.clock, self.sessions, self.link)

    def run(self, n, step=1.0):
        d = None
        for _ in range(n):
            self.clock.advance(step)
            if self.link.live:
                self.link.refresh()
            d = self.engine.tick()
        return d

    def used(self, day=MON):
        return self.store.get_usage(day).used_sec

    def events(self, typ=None):
        evs = self.store.peek_events(50_000)
        return [(e.type, e.subject, e.duration_sec) for e in evs if typ is None or e.type == typ]


def test_quota_3_minutes_end_to_end(tmp_path):
    env = Env(tmp_path, quota=3)
    env.run(170)
    assert env.engine.status() == "ok"
    d = env.run(15)
    assert d.mode == Mode.LOCKED and d.reason == LockReason.QUOTA
    state = env.link.of("state")[-1]
    assert state["mode"] == "locked" and state["lock_reason"] == "quota"
    assert state["policy_version"] == 1 and state["remaining_sec"] is None
    assert state["next_allowed_at"] is not None
    assert (EventType.locked, "quota", None) in env.events()
    warns = [m["minutes"] for m in env.link.of("warn")]
    assert warns == [5, 1]  # 10m threshold passed silently with the 5m one
    assert {s for _, s, _ in env.events(EventType.quota_warning)} == {"5m", "1m"}
    assert env.store.load_warnings(MON) == {(MON, 10), (MON, 5), (MON, 1)}
    assert 179 <= env.used() <= 181
    used = env.used()
    env.run(20)
    assert env.used() == used  # locked mode stops counting
    assert len(env.events(EventType.locked)) == 1
    assert env.engine.status() == "locked"


def test_state_sent_every_tick(tmp_path):
    env = Env(tmp_path)
    env.run(3)
    states = env.link.of("state")
    assert len(states) == 3
    assert states[-1]["mode"] == "allowed" and states[-1]["lock_reason"] is None


def test_idle_report_stops_counting(tmp_path):
    env = Env(tmp_path)
    env.link.idle = 400
    env.run(30)
    assert env.used() == 0
    assert env.events(EventType.app_start) == []


def test_session_locked_stops_counting(tmp_path):
    env = Env(tmp_path, sessions=FakeSessions(SessionInfo(SID, True)))
    env.run(30)
    assert env.used() == 0


def test_no_session_no_counting_and_nothing_sent(tmp_path):
    env = Env(tmp_path, sessions=FakeSessions(None))
    env.run(10)
    assert env.used() == 0
    assert env.link.sent == []
    assert env.sessions.launches == []


def test_counts_and_tracks_app(tmp_path):
    env = Env(tmp_path)
    env.run(10)
    assert env.used() == 10
    env.link.fg = "code.exe"
    env.run(5)
    assert (EventType.app_start, "chrome.exe", None) in env.events()
    assert (EventType.app_stop, "chrome.exe", 10) in env.events()
    assert env.store.get_app_session().fg_process == "code.exe"


def test_no_hello_means_not_enforcing_and_relaunch(tmp_path):
    env = Env(tmp_path, quota=0, hello=False)
    d = env.run(1)
    assert d.mode == Mode.NOT_ENFORCING
    assert env.sessions.launches == [SID]
    assert env.used() == 1  # dead helper still counts
    env.run(9)
    assert env.sessions.launches == [SID]  # at most once every 10 s
    env.run(1)
    assert env.sessions.launches == [SID, SID]
    env.run(15)
    assert len(env.sessions.launches) == 3
    assert env.engine.status() == "tray_unavailable"
    env.run(200)
    assert len(env.sessions.launches) == 3  # disabled until the 300 s retry
    env.run(110)
    assert len(env.sessions.launches) == 4
    # helper finally says hello: this is the session's first enforcing step, so the
    # login rule applies (already out of quota -> lock at once, no grace).
    env.link.connect()
    d = env.run(1)
    assert d.mode == Mode.LOCKED and d.newly_locked
    assert env.engine.status() == "locked"


def test_stale_helper_is_relaunched(tmp_path):
    env = Env(tmp_path)
    env.run(5)
    assert env.sessions.launches == []
    env.link.live = False  # helper killed: reports stop
    env.run(15)
    assert env.sessions.launches == []
    env.run(1)
    assert env.sessions.launches == [SID]


def test_disconnect_when_no_lock_ack_within_5s(tmp_path):
    env = Env(tmp_path, quota=0)
    d = env.run(1)
    assert d.mode == Mode.LOCKED and d.newly_locked  # session start: no grace
    env.run(4)
    assert env.sessions.disconnects == []
    env.run(1)
    assert env.sessions.disconnects == [SID]
    env.run(10)
    assert env.sessions.disconnects == [SID]  # once per lock episode


def test_relock_after_relogin_disconnects_again(tmp_path):
    env = Env(tmp_path, quota=0)
    env.run(6)
    assert env.sessions.disconnects == [SID]
    env.sessions.info = None  # disconnected session leaves the console
    env.run(3)
    env.sessions.info = SessionInfo(SID, False)
    # Same disconnected session comes back: its helper is still connected, no new hello.
    d = env.run(1)
    assert d.mode == Mode.LOCKED and not d.newly_locked
    env.run(5)
    assert env.sessions.disconnects == [SID, SID]


def test_relogin_new_session_waits_for_its_helper_hello(tmp_path):
    env = Env(tmp_path, quota=0)
    env.run(6)
    assert env.sessions.disconnects == [SID]
    env.sessions.info = SessionInfo(SID + 1, False)  # different session, old helper still alive
    env.run(8)
    assert env.sessions.disconnects == [SID]  # timer waits for a hello from the new session
    env.link.connect(sid=SID + 1)
    env.run(4)
    assert env.sessions.disconnects == [SID]
    env.run(2)
    assert env.sessions.disconnects == [SID, SID + 1]


def test_no_disconnect_when_acked(tmp_path):
    env = Env(tmp_path, quota=0)
    env.run(1)
    env.clock.advance(0.5)
    env.link.lock_ack_at = env.clock.monotonic()
    env.run(10)
    assert env.sessions.disconnects == []


def test_login_after_boot_with_slow_helper_locks_without_grace(tmp_path):
    # I1: the session starts before the helper's first hello; the first enforcing
    # step must still count as "session just started" (spec: no grace at login).
    env = Env(tmp_path, quota=0, hello=False, sessions=FakeSessions(None))
    env.run(3)
    env.sessions.info = SessionInfo(SID, False)
    d = env.run(3)
    assert d.mode == Mode.NOT_ENFORCING  # helper still starting
    env.link.connect()
    d = env.run(1)
    assert d.mode == Mode.LOCKED and d.newly_locked
    env.run(5)
    assert "grace" not in [s["mode"] for s in env.link.of("state")]
    assert len(env.events(EventType.locked)) == 1


def _relogin_while_locked(env):
    env.run(1)
    env.link.lock_ack_at = env.clock.monotonic()  # first session's overlay acked
    env.run(3)
    env.sessions.info = None
    env.link.live = False  # the old helper went with the session
    env.run(3)
    env.sessions.info = SessionInfo(SID + 1, False)  # logoff/logon gives a new session
    d = env.run(1)
    assert d.mode == Mode.LOCKED


def test_relogin_while_locked_slow_helper_not_disconnected(tmp_path):
    # I2: the 5 s ack timer starts at the new helper's hello, not at login.
    env = Env(tmp_path, quota=0)
    _relogin_while_locked(env)
    env.run(5)  # login + 6 s, no helper yet
    assert env.sessions.disconnects == []
    env.link.connect(sid=SID + 1)
    env.run(1)
    env.link.lock_ack_at = env.clock.monotonic()  # ack at login + 7 s
    env.run(10)
    assert env.sessions.disconnects == []


def test_relogin_hello_without_ack_disconnects_5s_after_hello(tmp_path):
    env = Env(tmp_path, quota=0)
    _relogin_while_locked(env)
    env.run(5)
    env.link.connect(sid=SID + 1)
    env.run(4)
    assert env.sessions.disconnects == []
    env.run(1)
    assert env.sessions.disconnects == [SID + 1]


def test_new_hello_while_locked_restarts_ack_timer(tmp_path):
    # A relaunched helper that never acks must still lead to a disconnect.
    env = Env(tmp_path, quota=0)
    env.run(1)
    env.link.lock_ack_at = env.clock.monotonic()
    env.run(10)
    assert env.sessions.disconnects == []
    env.link.connect()
    env.run(4)
    assert env.sessions.disconnects == []
    env.run(1)
    assert env.sessions.disconnects == [SID]


def test_status_not_stale_locked_after_session_ends(tmp_path):
    # M3
    env = Env(tmp_path, quota=0)
    env.run(1)
    assert env.engine.status() == "locked"
    env.sessions.info = None
    env.run(1)
    assert env.engine.status() == "not_enforcing"


def test_clock_back_3h_no_quota_gain_and_event(tmp_path):
    env = Env(tmp_path)
    env.run(10)
    env.clock.set_wall(env.clock.wall() - timedelta(hours=3))
    env.run(1)
    assert env.used() == 11
    assert env.used(MON - timedelta(days=1)) == 0
    assert (EventType.quota_warning, "clock_changed", None) in env.events()
    env.run(5)
    assert len(env.events(EventType.quota_warning)) == 1


def test_long_gap_is_capped_to_5s(tmp_path):
    env = Env(tmp_path)
    env.run(1, step=60)
    assert env.used() == 5


def test_midnight_rollover_splits_usage(tmp_path):
    env = Env(tmp_path, start=local(MON, 23, 59, 59))
    env.run(1, step=2)
    assert env.used(MON) == 1
    assert env.used(TUE) == 1
    env.run(3)
    assert env.used(TUE) == 4


def test_midnight_loads_new_day_warnings(tmp_path):
    env = Env(tmp_path, start=local(MON, 23, 59, 50), quota=3)
    # Tuesday's 10m/5m warnings were already shown (e.g. by a previous run).
    env.store.add_warning(TUE, 5)
    env.store.add_warning(TUE, 10)
    env.run(15)  # crosses midnight with 180 s of Tuesday quota left
    assert env.used(TUE) > 0
    assert env.link.of("warn") == []


def test_restart_preserves_usage_and_closes_app_session_once(tmp_path):
    env = Env(tmp_path)
    env.run(10)
    assert env.store.get_app_session() is not None
    # crash: no shutdown(); a new engine starts on the same store
    env2 = Env(tmp_path, store=env.store, clock=env.clock)
    assert env.store.get_app_session() is None
    assert env2.events(EventType.app_stop) == [(EventType.app_stop, "chrome.exe", 10)]
    Env(tmp_path, store=env.store, clock=env.clock)
    assert len(env2.events(EventType.app_stop)) == 1
    assert env2.used() == 10
    env2.run(5)
    assert env2.used() == 15


def test_shutdown_closes_app_and_saves_anchor(tmp_path):
    env = Env(tmp_path)
    env.run(10)
    env.engine.shutdown()
    assert env.store.get_app_session() is None
    assert (EventType.app_stop, "chrome.exe", 10) in env.events()
    assert env.link.sent[-1]["type"] == "shutdown"
    assert env.store.get_anchor() is not None


def test_anchor_saved_every_30s(tmp_path):
    env = Env(tmp_path)
    env.run(29)
    assert env.store.get_anchor() is None
    env.run(1)
    a = env.store.get_anchor()
    assert a is not None and a.boot_id == "boot"


def test_no_policy_not_enforcing_but_counts(tmp_path):
    env = Env(tmp_path, policy=False)
    d = env.run(5)
    assert d.mode == Mode.NOT_ENFORCING
    assert env.used() == 5
    assert env.engine.status() == "not_enforcing"
    assert env.link.of("state")[-1]["policy_version"] is None


def test_remote_lock_from_store(tmp_path):
    env = Env(tmp_path)
    env.run(2)
    env.store.set_state("remote_lock", "1")
    d = env.run(1)
    assert d.mode == Mode.LOCKED and d.reason == LockReason.REMOTE
    assert (EventType.locked, "remote", None) in env.events()


def _tray_dead(tmp_path):
    """Helper never answers: after three failed launches the tray is unavailable."""
    env = Env(tmp_path, quota=1440, hello=False)
    env.run(60)
    assert env.engine.status() == "tray_unavailable" and env.engine.monitoring_suspended
    return env


def test_no_tray_icon_stops_usage_counting_and_events(tmp_path):
    env = _tray_dead(tmp_path)
    used, queued = env.used(), len(env.events())
    env.engine._emit_now(EventType.blocked_app, "game.exe")  # a collector thread still calling in
    env.run(100)
    assert env.used() == used  # nothing counted while the child cannot see the icon
    assert len(env.events()) == queued  # nothing queued either
    assert env.store.get_app_session() is None


def test_monitoring_resumes_when_the_icon_is_back(tmp_path):
    env = _tray_dead(tmp_path)
    used = env.used()
    env.run(250)  # still disabled until the 300 s retry
    assert env.used() == used
    env.run(60)  # retry launches the helper again
    env.link.connect()
    env.run(10)
    assert not env.engine.monitoring_suspended
    assert env.used() >= used + 9
    env.engine._emit_now(EventType.blocked_app, "game.exe")
    assert (EventType.blocked_app, "game.exe", None) in env.events()


def test_other_not_enforcing_reasons_keep_monitoring(tmp_path):
    env = Env(tmp_path, policy=False)  # no policy yet, but the icon is shown
    env.run(5)
    assert env.engine.status() == "not_enforcing" and not env.engine.monitoring_suspended
    assert env.used() == 5


def test_stale_helper_processes_of_the_same_exe_and_session_are_found():
    from types import SimpleNamespace as NS

    from ogk_agent.service.session import stale_helper_pids

    exe = r"C:\Program Files\OGK\ogk-helper.exe"
    procs = [NS(pid=1, info={"exe": exe}), NS(pid=2, info={"exe": exe.upper()}),  # same exe, any case
             NS(pid=3, info={"exe": exe}),  # other session
             NS(pid=4, info={"exe": r"C:\Windows\notepad.exe"}), NS(pid=5, info={"exe": None}),
             NS(pid=6, info={"exe": exe})]  # vanishes while we look
    sessions = {1: 2, 2: 2, 3: 5, 4: 2, 5: 2}

    def session_of(pid):
        if pid not in sessions:
            raise OSError("gone")
        return sessions[pid]

    assert stale_helper_pids(procs, exe, 2, session_of) == [1, 2]
