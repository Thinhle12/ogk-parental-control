from datetime import datetime, timezone

from ogk_shared.enums import EventType

from ogk_agent.core.usage import AppSession, AppTracker, counts

T = datetime(2026, 12, 7, 3, 0, tzinfo=timezone.utc)


def test_idle_over_5_minutes_not_counted():
    assert counts(True, False, 300, 2) is False
    assert counts(True, False, 299, 2) is True


def test_session_locked_not_counted():
    assert counts(False, False, 0, 2) is False


def test_locked_mode_not_counted():
    assert counts(True, True, 0, 2) is False


def test_silent_helper_still_counted():
    assert counts(True, False, 999, 16) is True
    assert counts(True, False, None, None) is True


def test_app_switch_emits_stop_then_start():
    tr = AppTracker(None)
    ev = tr.tick(True, "chrome.exe", T, 1)
    assert [e.type for e in ev] == [EventType.app_start]
    for _ in range(29):
        assert tr.tick(True, "chrome.exe", T, 1) == []
    ev = tr.tick(True, "word.exe", T, 1)
    assert [(e.type, e.subject, e.duration_sec) for e in ev] == [
        (EventType.app_stop, "chrome.exe", 30),
        (EventType.app_start, "word.exe", None),
    ]
    assert tr.current.active_sec == 1


def test_idle_closes_session_with_active_seconds_only():
    tr = AppTracker(None)
    for _ in range(10):
        tr.tick(True, "a.exe", T, 1)
    ev = tr.tick(False, "a.exe", T, 1)
    assert [(e.type, e.duration_sec) for e in ev] == [(EventType.app_stop, 10)]
    assert tr.current is None
    assert tr.tick(False, "a.exe", T, 1) == []


def test_none_process_closes_and_close():
    tr = AppTracker(AppSession("a.exe", T, 4.4))
    ev = tr.tick(True, None, T, 1)
    assert ev[0].duration_sec == 4 and tr.current is None
    tr.tick(True, "b.exe", T, 1)
    assert len(tr.close(T)) == 1 and tr.current is None
    assert tr.close(T) == []


def test_exe_name_normalized():
    tr = AppTracker(None)
    ev = tr.tick(True, r"C:\X\Chrome.EXE", T, 1)
    assert ev[0].subject == "chrome.exe"
    ev = tr.tick(True, "/usr/bin/Foo", T, 1)
    assert [e.subject for e in ev] == ["chrome.exe", "foo"]
    ev = tr.tick(True, "a" * 300, T, 1)
    assert len(ev[1].subject) == 253
    assert tr.tick(True, "C:\\X\\", T, 1)[0].type == EventType.app_stop
    assert tr.current is None


def test_own_ogk_windows_are_not_app_statistics():
    from datetime import datetime, timezone

    from ogk_agent.core.usage import AppTracker

    t0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc)
    tr = AppTracker(None)
    assert [e.subject for e in tr.tick(True, "msedge.exe", t0, 1)] == ["msedge.exe"]
    out = tr.tick(True, "OGK-Helper.exe", t0, 1)  # the child opened the "today" window
    assert [(e.type.value, e.subject) for e in out] == [("app_stop", "msedge.exe")]
    assert tr.tick(True, "ogk-helper.exe", t0, 1) == [] and tr.current is None
    assert [e.subject for e in tr.tick(True, "msedge.exe", t0, 1)] == ["msedge.exe"]
