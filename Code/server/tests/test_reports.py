from datetime import datetime

import pytest

from app.models import ChildRequest


@pytest.fixture(autouse=True)
def _now(frozen_now):
    frozen_now.set(datetime(2026, 12, 6, 10, 0, 0))  # 17:00 on 2026-12-06 in Asia/Ho_Chi_Minh
    return frozen_now


@pytest.fixture
def dev(enrolled_device, device_client):
    return device_client(enrolled_device[1])


_n = 0


def ev(type_, subject, duration=None, ts="2026-12-06T08:00:00+00:00", key=None):
    global _n
    _n += 1
    return {
        "idempotency_key": key or f"rep-key-{_n:08d}",
        "ts": ts,
        "type": type_,
        "subject": subject,
        "duration_sec": duration,
    }


def post(c, *events):
    r = c.post("/events", json={"events": list(events)})
    assert r.status_code == 200
    return r


def summary(c, child, range_="day"):
    r = c.get("/reports/summary", params={"child_id": child, "range": range_})
    assert r.status_code == 200, r.text
    return r.json()


def test_day_total_sums_app_stop_only(dev, parent_client, child):
    post(dev, ev("app_start", "chrome.exe", 999), ev("app_stop", "chrome.exe", 100), ev("app_stop", "game.exe", 50))
    s = summary(parent_client, child)
    assert s["range"] == "day"
    assert s["buckets"] == [{"date": "2026-12-06", "total_sec": 150}]
    assert s["top_apps"] == [
        {"subject": "chrome.exe", "total_sec": 100},
        {"subject": "game.exe", "total_sec": 50},
    ]


def test_duplicate_event_not_double_counted(dev, parent_client, child):
    e = ev("app_stop", "chrome.exe", 100, key="dup-key-00000001")
    post(dev, e)
    post(dev, e)
    assert summary(parent_client, child)["buckets"][0]["total_sec"] == 100


def test_vn_day_boundary(dev, parent_client, child):
    post(
        dev,
        ev("app_stop", "a.exe", 600, ts="2026-12-05T16:30:00+00:00"),  # 23:30 VN on the 5th
        ev("app_stop", "a.exe", 300, ts="2026-12-05T17:30:00+00:00"),  # 00:30 VN on the 6th
    )
    assert summary(parent_client, child, "day")["buckets"] == [{"date": "2026-12-06", "total_sec": 300}]
    week = {b["date"]: b["total_sec"] for b in summary(parent_client, child, "week")["buckets"]}
    assert week["2026-12-05"] == 600 and week["2026-12-06"] == 300


def test_week_has_7_buckets_including_zero_days(dev, parent_client, child):
    post(dev, ev("app_stop", "a.exe", 60, ts="2026-12-03T05:00:00+00:00"))
    b = summary(parent_client, child, "week")["buckets"]
    assert [x["date"] for x in b] == [
        "2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05", "2026-12-06",
    ]
    assert [x["total_sec"] for x in b] == [0, 0, 0, 60, 0, 0, 0]


def test_top_apps_limited_to_10_sorted_desc(dev, parent_client, child):
    post(dev, *[ev("app_stop", f"app{i:02d}.exe", 10 * (i + 1)) for i in range(12)])
    top = summary(parent_client, child)["top_apps"]
    assert len(top) == 10
    assert [t["total_sec"] for t in top] == sorted((t["total_sec"] for t in top), reverse=True)
    assert top[0] == {"subject": "app11.exe", "total_sec": 120}


def test_top_domains_by_count(dev, parent_client, child):
    post(dev, *[ev("domain_query", "a.com") for _ in range(3)], ev("domain_query", "b.com"))
    assert summary(parent_client, child)["top_domains"] == [
        {"subject": "a.com", "count": 3},
        {"subject": "b.com", "count": 1},
    ]


def test_blocked_count(dev, parent_client, child):
    post(dev, ev("blocked_app", "x.exe"), ev("blocked_domain", "bad.com"), ev("blocked_domain", "bad2.com"),
         ev("domain_query", "ok.com"))
    assert summary(parent_client, child)["blocked_count"] == 3


def test_recent_requests_max_10(dev, parent_client, child, enrolled_device, db):
    for i in range(12):
        db.add(ChildRequest(child_id=child, device_id=enrolled_device[0], type="extend_time", message=f"m{i}"))
    db.commit()
    rr = summary(parent_client, child)["recent_requests"]
    assert len(rr) == 10
    assert set(rr[0]) == {"id", "type", "status", "message", "response_message", "created_at"}
    assert rr[0]["id"] > rr[-1]["id"]


def test_child_device_can_read_same_report(dev, parent_client, child):
    post(dev, ev("app_stop", "a.exe", 42))
    assert summary(dev, child) == summary(parent_client, child)


def test_foreign_parent_404(parent_client_b, child_of_a):
    r = parent_client_b.get("/reports/summary", params={"child_id": child_of_a, "range": "day"})
    assert r.status_code == 404


def test_invalid_range_422(parent_client, child):
    r = parent_client.get("/reports/summary", params={"child_id": child, "range": "month"})
    assert r.status_code == 422
