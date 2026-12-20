import json
import threading
from datetime import UTC, datetime

from ogk_shared.enums import EventType
from ogk_shared.policy_schema import PolicyRules

from ogk_agent.core.appblock import ProcInfo
from ogk_agent.service.appblock import AppBlocker
from ogk_agent.service.procscan import HashCache
from ogk_agent.store.repo import StoredPolicy

H = "a" * 64


def rules_json(app_rules):
    return json.dumps({
        "daily_quota": {"weekday_minutes": 120, "weekend_minutes": 120},
        "weekly_schedule": [[True] * 48 for _ in range(7)],
        "app_rules": app_rules, "domain_rules": [], "safe_search_enforced": True,
        "offline_fallback": "fail_open", "offline_fallback_after_days": 3,
    })


def rule(name, action="block", sha=None):
    return {"process_name": name, "sha256": sha, "action": action, "category": "game"}


class FakeStore:
    def __init__(self, state="enrolled", policy=None):
        self.device = type("D", (), {"state": state})() if state else None
        self.policy = policy

    def get_device(self):
        return self.device

    def get_policy(self):
        return self.policy


class FakeLink:
    def __init__(self, hello=1.0):
        self.sent, self.hello_received_at = [], hello

    def send(self, msg):
        self.sent.append(json.loads(msg))


class Src:
    def __init__(self):
        self.procs = []
        self.boom = 0

    def list(self):
        if self.boom:
            self.boom -= 1
            raise RuntimeError("x")
        return list(self.procs)


def P(pid, name, sha=None, path="C:/x/a.exe"):
    return ProcInfo(pid, float(pid), name, path, sha)


class Env:
    def __init__(self, app_rules, state="enrolled", version=1, hello=1.0):
        pol = StoredPolicy(1, version, rules_json(app_rules), "sig") if app_rules is not None else None
        self.store = FakeStore(state, pol)
        self.src, self.link, self.events, self.killed = Src(), FakeLink(hello), [], []
        self.t = 0.0
        self.cache = HashCache()
        self.b = AppBlocker(self.store, self.src, self.cache, self.link, self.events.append,
                            lambda: datetime(2026, 1, 1, tzinfo=UTC), lambda: self.t, self._kill)

    def _kill(self, pid, ctime):
        self.killed.append(pid)
        return pid not in getattr(self, "gone", set())


def test_name_rule_kills_and_reports():
    e = Env([rule("game.exe")])
    e.src.procs = [P(1, "Game.exe")]
    assert e.b.scan_once() == ["game.exe"]
    assert e.killed == [1]
    assert [(ev.type, ev.subject) for ev in e.events] == [(EventType.blocked_app, "game.exe")]
    assert e.link.sent == [{"v": 1, "type": "blocked", "app": "game.exe", "category": "game", "by_hash": False}]


def test_renamed_by_hash_is_killed(tmp_path):
    f = tmp_path / "game.exe"
    f.write_bytes(b"notepad")
    import hashlib
    h = hashlib.sha256(b"notepad").hexdigest()
    e = Env([rule("notepad.exe", sha=h)])
    e.src.procs = [P(1, "game.exe", sha=None, path=str(f))]
    assert e.b.scan_once() == []  # hash pending: queued, not killed yet
    e.b.drain_hashes()
    e.src.procs = [P(1, "game.exe", sha=e.cache.get(str(f)), path=str(f))]
    assert e.b.scan_once() == ["game.exe"]


def test_hash_pending_over_5s_is_not_killed():
    e = Env([rule("n.exe", sha=H)])
    e.src.procs = [P(1, "game.exe", path="C:/x/never.exe")]
    assert e.b.scan_once() == []
    e.t = 6.0
    assert e.b.scan_once() == [] and e.killed == []


def test_name_rule_still_kills_while_hash_pending():
    e = Env([rule("game.exe"), rule("n.exe", sha=H)])
    e.src.procs = [P(1, "game.exe", path="C:/x/never.exe")]
    assert e.b.scan_once() == ["game.exe"]


def test_second_launch_killed_again_but_one_event_per_30s():
    e = Env([rule("game.exe")])
    for pid, t in [(1, 0.0), (2, 5.0), (3, 31.0)]:
        e.t = t
        e.src.procs = [P(pid, "game.exe")]
        assert e.b.scan_once() == ["game.exe"]
    assert e.killed == [1, 2, 3]
    assert len(e.events) == 2 and len(e.link.sent) == 2


def test_protected_rule_never_kills():
    e = Env([rule("explorer.exe")])
    e.src.procs = [P(1, "explorer.exe")]
    assert e.b.scan_once() == [] and e.killed == []


def test_not_enrolled_or_no_policy_does_nothing():
    for kw in ({"state": "revoked"}, {"state": None}):
        e = Env([rule("game.exe")], **kw)
        e.src.procs = [P(1, "game.exe")]
        assert e.b.scan_once() == []
    e = Env(None)
    e.src.procs = [P(1, "game.exe")]
    assert e.b.scan_once() == []


def test_policy_change_takes_effect_next_scan():
    e = Env([rule("game.exe")])
    e.src.procs = [P(1, "other.exe")]
    assert e.b.scan_once() == []
    e.store.policy = StoredPolicy(1, 2, rules_json([rule("other.exe")]), "sig")
    assert e.b.scan_once() == ["other.exe"]


def test_bad_policy_json_enforces_nothing():
    e = Env([rule("game.exe")])
    e.store.policy = StoredPolicy(1, 1, "{not json", "sig")
    e.src.procs = [P(1, "game.exe")]
    assert e.b.scan_once() == []


def test_pending_notices_capped_at_5_and_flushed_on_hello():
    e = Env([rule(f"a{i}.exe") for i in range(8)], hello=None)
    for i in range(8):
        e.t = float(i)
        e.src.procs = [P(i + 1, f"a{i}.exe")]
        e.b.scan_once()
    assert e.link.sent == [] and len(e.events) == 8
    e.link.hello_received_at = 9.0
    e.src.procs = []
    e.b.scan_once()
    assert [m["app"] for m in e.link.sent] == [f"a{i}.exe" for i in range(3, 8)]


def test_kill_returns_false_no_event():
    e = Env([rule("game.exe")])
    e.gone = {1}
    e.src.procs = [P(1, "game.exe")]
    assert e.b.scan_once() == [] and e.events == []


def test_scan_exception_does_not_stop_run():
    e = Env([rule("game.exe")])
    e.src.boom = 1
    e.src.procs = [P(1, "game.exe")]
    stop = threading.Event()
    orig = e.b.scan_once

    def counting():
        try:
            return orig()
        finally:
            if e.killed:
                stop.set()

    e.b.scan_once = counting
    import ogk_agent.service.appblock as mod
    mod.SCAN_SEC, old = 0.01, mod.SCAN_SEC
    try:
        t = threading.Thread(target=e.b.run, args=(stop,))
        t.start()
        t.join(5)
    finally:
        mod.SCAN_SEC = old
    assert not t.is_alive() and e.killed


def test_hash_failure_is_retried_after_ttl_not_forever(tmp_path):
    f = tmp_path / "late.exe"
    e = Env([rule("n.exe", sha=H)])
    e.src.procs = [P(1, "late.exe", path=str(f))]
    e.b.scan_once()
    e.b.drain_hashes()  # file missing: first hash attempt fails
    f.write_bytes(b"now exists")
    e.t = 1.0
    e.b.scan_once()
    e.b.drain_hashes()
    assert e.cache.get(str(f)) is None  # still inside the retry window
    e.t = 40.0
    e.b.scan_once()
    e.b.drain_hashes()
    assert e.cache.get(str(f)) is not None


def test_suspended_blocker_neither_kills_nor_reports():
    e = Env([rule("game.exe")])
    e.src.procs = [P(1, "game.exe")]
    off = [True]
    e.b._suspended = lambda: off[0]
    assert e.b.scan_once() == [] and e.killed == [] and e.events == [] and e.link.sent == []
    off[0] = False  # tray icon back
    assert e.b.scan_once() == ["game.exe"]
