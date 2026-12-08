import json

import pytest

from ogk_agent.net.client import NetworkError
from ogk_agent.service.today import TodayProvider

SUMMARY = {"range": "day", "buckets": [{"date": "2026-12-08", "total_sec": 6000}],
           "top_apps": [{"subject": f"app{i}.exe", "total_sec": 100 - i} for i in range(8)],
           "top_domains": [{"subject": "wikipedia.org", "count": 2}], "blocked_count": 3, "recent_requests": []}
AUDIT = {"items": [{"actor_type": "parent", "actor_id": 1, "action": "policy.create", "target_type": "policy", "target_id": 1,
                    "old_value": None, "new_value": {"secret": "x"}, "ip_address": "10.0.0.9", "created_at": "2026-12-08T03:26:00Z"}] * 7,
         "total": 7}


class Fetch:
    def __init__(self):
        self.calls, self.fail = [], False

    def __call__(self, path):
        self.calls.append(path)
        if self.fail:
            raise NetworkError("down")
        return SUMMARY if path.startswith("/reports") else AUDIT


def make(fetch=None):
    fetch = fetch or Fetch()
    sent, t = [], {"now": 0.0}
    p = TodayProvider(fetch, 4, lambda b: sent.append(json.loads(b)), lambda: t["now"], run_async=False)
    return p, fetch, sent, t


def test_builds_compact_today_message():
    p, fetch, sent, _ = make()
    p.request()
    m = sent[0]
    assert m["type"] == "today" and m["ok"] is True and m["total_sec"] == 6000 and m["blocked"] == 3
    assert len(m["apps"]) == 5 and m["apps"][0] == ["app0.exe", 100] and m["domains"] == [["wikipedia.org", 2]]
    assert len(m["audit"]) == 5 and m["audit"][0] == ["2026-12-08T03:26:00Z", "parent", "policy.create"]
    assert "10.0.0.9" not in json.dumps(m) and "secret" not in json.dumps(m)
    assert fetch.calls == ["/reports/summary?child_id=4&range=day", "/audit?child_id=4&limit=5"]


def test_cached_for_five_minutes_then_refetched():
    p, fetch, sent, t = make()
    p.request()
    t["now"] = 299
    p.request()
    assert len(fetch.calls) == 2 and len(sent) == 2
    t["now"] = 301
    p.request()
    assert len(fetch.calls) == 4


def test_offline_uses_last_good_data():
    p, fetch, sent, t = make()
    p.request()
    fetch.fail = True
    t["now"] = 1000
    p.request()
    assert sent[1]["ok"] is True and sent[1]["total_sec"] == 6000


def test_offline_with_nothing_cached_says_not_ok():
    f = Fetch()
    f.fail = True
    p, _, sent, _ = make(f)
    p.request()
    assert sent == [{"v": 1, "type": "today", "ok": False}]


def test_garbage_server_reply_is_not_ok():
    class Bad(Fetch):
        def __call__(self, path):
            return {"unexpected": 1}
    p, _, sent, _ = make(Bad())
    p.request()
    assert sent[0]["ok"] is False


def test_send_failure_does_not_raise():
    p = TodayProvider(Fetch(), 4, lambda b: (_ for _ in ()).throw(OSError("pipe gone")), lambda: 0.0, run_async=False)
    p.request()


def test_wide_characters_never_leave_the_child_with_a_dead_click():
    wide = "\U0001d49c" * 60  # 4 bytes each in UTF-8

    class Wide(Fetch):
        def __call__(self, path):
            if path.startswith("/reports"):
                return {**SUMMARY, "top_apps": [{"subject": wide, "total_sec": 5}] * 5,
                        "top_domains": [{"subject": wide, "count": 1}] * 5}
            return {"items": [{"actor_type": "parent", "action": wide, "created_at": "2026-12-08T03:26:00Z"}] * 5, "total": 5}
    p, _, sent, _ = make(Wide())
    p.request()
    assert len(sent) == 1 and sent[0]["type"] == "today"


def test_busy_request_still_gets_an_answer():
    import threading
    gate, started = threading.Event(), threading.Event()

    class Slow(Fetch):
        def __call__(self, path):
            started.set()
            gate.wait(3)
            return super().__call__(path)
    sent = []
    p = TodayProvider(Slow(), 4, lambda b: sent.append(json.loads(b)), lambda: 0.0)
    p.request()
    assert started.wait(2)
    p.request()
    import time
    for _ in range(40):
        if sent:
            break
        time.sleep(0.05)
    assert sent and sent[0]["ok"] is False
    gate.set()
