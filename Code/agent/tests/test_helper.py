"""Session helper: pure decision logic (no windows are opened here)."""

import json
import sys
from pathlib import Path

import pytest

from ogk_agent.helper.main import HelperController, parse_args
from ogk_agent.helper.overlay import (
    format_grace_text,
    format_lock_text,
    format_warning_text,
    monitor_geometry,
)
from ogk_agent.helper.tray import STARTUP_TOAST, format_status, make_icon_image

win_only = pytest.mark.skipif(sys.platform != "win32", reason="Win32 input/window APIs")

HELPER_DIR = Path(__file__).resolve().parents[1] / "ogk_agent" / "helper"


# --- lock text (NT4) ---------------------------------------------------------

def test_lock_text_reasons():
    cases = {
        "quota": "Hôm nay em đã dùng hết thời gian",
        "schedule": "Bây giờ ngoài khung giờ được dùng máy",
        "remote": "Phụ huynh đã khóa máy từ xa",
        "offline": "Máy mất kết nối với phụ huynh quá lâu",
    }
    for reason, title in cases.items():
        t, body = format_lock_text(reason, 7, None)
        assert t == title
        assert body == "Luật do phụ huynh đặt (phiên bản 7)"


def test_lock_text_next_allowed_in_local_time():
    # 01:30 UTC == 08:30 Asia/Ho_Chi_Minh
    _, body = format_lock_text("schedule", 3, "2026-12-08T01:30:00+00:00")
    assert body == "Luật do phụ huynh đặt (phiên bản 3)\nĐược dùng lại lúc 08:30"
    _, body = format_lock_text("quota", 3, "2026-12-08T00:00:00+07:00")
    assert body.endswith("Được dùng lại lúc 00:00")


def test_lock_text_unknown_values():
    title, body = format_lock_text(None, None, "not-a-date")
    assert title == "Máy đang bị khóa"
    assert body == "Luật do phụ huynh đặt"


def test_grace_and_warning_text():
    assert format_grace_text(60) == "Máy sẽ khóa sau 60 giây — hãy lưu bài"
    assert format_grace_text(-3) == "Máy sẽ khóa sau 0 giây — hãy lưu bài"
    assert format_warning_text(10) == "Còn 10 phút nữa máy sẽ khóa"


def test_monitor_geometry_handles_negative_origin():
    assert monitor_geometry((0, 0, 1920, 1080)) == "1920x1080+0+0"
    assert monitor_geometry((-1280, -200, 0, 824)) == "1280x1024+-1280+-200"


# --- tray ----------------------------------------------------------------------

def test_tray_status_text():
    assert format_status("allowed", 3900) == "OGK — còn lại: 01:05"
    assert format_status("warning", 59) == "OGK — còn lại: 00:00"
    assert format_status("allowed", None) == "OGK — không giới hạn"
    assert format_status("not_enforcing", None) == "OGK — không giới hạn"
    assert format_status("locked", 0) == "OGK — đang khóa"
    assert format_status("allowed", -5) == "OGK — còn lại: 00:00"


def test_startup_toast_text():
    assert STARTUP_TOAST == "OGK đang hỗ trợ bạn quản lý thời gian dùng máy"


def test_icon_image_is_generated():
    img = make_icon_image()
    assert img.size == (64, 64)


def test_parse_args():
    assert parse_args([]).dev is False
    assert parse_args(["--dev"]).dev is True
    assert parse_args(["--dev-demo"]).dev_demo is True


# --- controller -----------------------------------------------------------------

class FakeUI:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        def record(*args):
            self.calls.append((name, *args))
        return record

    def named(self, name):
        return [c for c in self.calls if c[0] == name]


def make_controller():
    ui = FakeUI()
    sent = []
    ctl = HelperController(ui, lambda b: sent.append(json.loads(b)), pid=42, session_id=3,
                           version="0.1.0")
    return ctl, ui, sent


def state(mode, remaining=None, reason=None, version=5, next_at=None):
    return {"v": 1, "type": "state", "mode": mode, "remaining_sec": remaining,
            "lock_reason": reason, "policy_version": version, "next_allowed_at": next_at}


def acks(sent, what):
    return [m for m in sent if m["type"] == "ack" and m["what"] == what]


def test_hello_waits_for_tray_and_connection():
    ctl, _, sent = make_controller()
    ctl.on_connected()
    assert sent == []
    ctl.on_tray_ready()
    assert sent == [{"v": 1, "type": "hello", "pid": 42, "session_id": 3,
                     "helper_version": "0.1.0"}]
    ctl.on_disconnected()
    ctl.on_connected()
    assert [m["type"] for m in sent] == ["hello", "hello"]


def test_tray_ready_sends_startup_toast_once():
    ctl, ui, _ = make_controller()
    ctl.on_tray_ready()
    assert ui.named("notify") == [("notify", STARTUP_TOAST)]


def test_report_only_after_hello():
    ctl, _, sent = make_controller()
    ctl.send_report(12, "game.exe")
    assert sent == []
    ctl.on_tray_ready()
    ctl.on_connected()
    ctl.send_report(12, "game.exe")
    assert sent[-1] == {"v": 1, "type": "report", "idle_sec": 12, "fg_process": "game.exe"}


def test_lock_shown_and_acked_once_per_episode():
    ctl, ui, sent = make_controller()
    ctl.on_tray_ready()
    ctl.on_connected()
    ctl.on_message(state("locked", 0, "quota", 5))
    ctl.on_message(state("locked", 0, "quota", 5))
    assert ui.named("show_lock") == [("show_lock", *format_lock_text("quota", 5, None))]
    assert len(acks(sent, "lock_shown")) == 1
    assert ui.named("set_tooltip")[-1] == ("set_tooltip", "OGK — đang khóa")

    ctl.on_message(state("allowed", 600))
    assert ui.named("hide_lock") == [("hide_lock",)]
    ctl.on_message(state("locked", 0, "remote", 5))
    assert len(ui.named("show_lock")) == 2
    assert len(acks(sent, "lock_shown")) == 2


def test_lock_text_change_reshows_and_reacks():
    ctl, ui, sent = make_controller()
    ctl.on_tray_ready()
    ctl.on_connected()
    ctl.on_message(state("locked", 0, "quota", 5))
    ctl.on_message(state("locked", 0, "schedule", 5))
    assert len(ui.named("show_lock")) == 2
    assert len(acks(sent, "lock_shown")) == 2


def test_reconnect_while_locked_keeps_overlay_and_reacks():
    ctl, ui, sent = make_controller()
    ctl.on_tray_ready()
    ctl.on_connected()
    ctl.on_message(state("locked", 0, "quota", 5))
    ctl.on_disconnected()
    assert ui.named("hide_lock") == []
    ctl.on_connected()
    assert sent[-1]["type"] == "hello"
    assert len(acks(sent, "lock_shown")) == 1  # not acked before a locked state
    ctl.on_message(state("locked", 0, "quota", 5))
    assert len(ui.named("show_lock")) == 1  # still visible, not re-created
    assert len(acks(sent, "lock_shown")) == 2


def test_grace_countdown_then_lock():
    ctl, ui, _ = make_controller()
    ctl.on_message(state("grace", 60))
    ctl.on_message(state("grace", 59))
    assert ui.named("show_grace") == [("show_grace", 60), ("show_grace", 59)]
    ctl.on_message(state("locked", 0, "quota"))
    assert ("hide_grace",) in ui.calls
    assert ui.calls.index(("hide_grace",)) < ui.calls.index(ui.named("show_lock")[0])


def test_grace_hidden_when_back_to_allowed():
    ctl, ui, _ = make_controller()
    ctl.on_message(state("grace", 30))
    ctl.on_message(state("allowed", 3600))
    assert ui.named("hide_grace") == [("hide_grace",)]
    ctl.on_message(state("allowed", 3599))
    assert len(ui.named("hide_grace")) == 1


def test_tooltip_follows_state():
    ctl, ui, _ = make_controller()
    ctl.on_message(state("allowed", 3900))
    ctl.on_message(state("allowed", 3899))
    ctl.on_message(state("allowed", 3840))
    assert [c[1] for c in ui.named("set_tooltip")] == ["OGK — còn lại: 01:05",
                                                       "OGK — còn lại: 01:04"]


def test_warn_shows_and_acks():
    ctl, ui, sent = make_controller()
    ctl.on_tray_ready()
    ctl.on_connected()
    ctl.on_message({"v": 1, "type": "warn", "minutes": 5})
    assert ui.named("show_warning") == [("show_warning", 5)]
    assert len(acks(sent, "warn_shown")) == 1


def test_warn_ack_waits_for_hello():
    ctl, ui, sent = make_controller()
    ctl.on_connected()  # tray not ready: no hello yet
    ctl.on_message({"v": 1, "type": "warn", "minutes": 1})
    assert ui.named("show_warning") == [("show_warning", 1)]
    assert sent == []


def test_lock_before_hello_acked_on_next_locked_state():
    ctl, _, sent = make_controller()
    ctl.on_connected()
    ctl.on_message(state("locked", 0, "quota"))
    assert acks(sent, "lock_shown") == []
    ctl.on_tray_ready()
    assert acks(sent, "lock_shown") == []
    ctl.on_message(state("locked", 0, "quota"))
    assert len(acks(sent, "lock_shown")) == 1


def test_toast_and_shutdown():
    ctl, ui, _ = make_controller()
    ctl.on_message({"v": 1, "type": "toast", "text": "Phụ huynh cộng thêm 15 phút"})
    assert ui.named("notify") == [("notify", "Phụ huynh cộng thêm 15 phút")]
    ctl.on_message({"v": 1, "type": "shutdown"})
    assert ui.named("quit") == [("quit",)]


def test_malformed_state_does_not_crash():
    ctl, ui, _ = make_controller()
    ctl.on_message({"v": 1, "type": "state", "mode": "bogus", "remaining_sec": "x"})
    ctl.on_message({"v": 1, "type": "warn", "minutes": "x"})
    assert ui.named("show_lock") == []
    assert ui.named("show_warning") == []


def test_send_failure_is_swallowed():
    ui = FakeUI()

    def broken(_b):
        raise ConnectionError("gone")

    ctl = HelperController(ui, broken, pid=1, session_id=1, version="0.1.0")
    ctl.on_tray_ready()
    ctl.on_connected()  # hello fails silently
    ctl.on_message(state("locked", 0, "quota"))
    assert len(ui.named("show_lock")) == 1


# --- NT2 / Win32 probes ---------------------------------------------------------

def test_no_window_title_api_used():
    sources = list(HELPER_DIR.glob("*.py"))
    assert sources
    for path in sources:
        assert "GetWindowText" not in path.read_text(encoding="utf-8"), path.name


@win_only
def test_idle_seconds_is_int_nonnegative():
    from ogk_agent.helper.idle import idle_seconds

    value = idle_seconds()
    assert type(value) is int and value >= 0


@win_only
def test_foreground_exe_returns_name_or_none():
    from ogk_agent.helper.foreground import foreground_exe

    name = foreground_exe()
    assert name is None or (isinstance(name, str) and name and "\\" not in name)


# --- pipe link: the Tk thread never blocks on pipe writes ------------------------

class FakeClient:
    """Connects at once; ``messages`` blocks until close; ``send`` may block or fail."""

    def __init__(self, send_gate=None, fail=False):
        import threading

        self.closed = threading.Event()
        self.send_gate = send_gate
        self.fail = fail
        self.sent = []

    def connect(self, timeout_sec=5):
        pass

    def messages(self):
        self.closed.wait(10)
        return iter(())

    def send(self, data):
        if self.fail:
            raise ConnectionError("broken")
        if self.send_gate is not None:
            self.send_gate.wait(10)
        self.sent.append(data)

    def close(self):
        self.closed.set()


def wait_until(pred, timeout=3.0):
    import time

    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


def drain(q):
    out = []
    while not q.empty():
        out.append(q.get_nowait()[0])
    return out


def test_link_send_does_not_block_when_pipe_write_hangs():
    import queue
    import threading
    import time

    from ogk_agent.helper.main import _PipeLink

    gate = threading.Event()
    client = FakeClient(send_gate=gate)
    events = queue.Queue()
    link = _PipeLink(events, verify_server=False, client_factory=lambda: client,
                     reconnect_sec=0.05)
    link.start()
    try:
        assert wait_until(lambda: link.connected)
        start = time.monotonic()
        for _ in range(20):
            link.send(b"x\n")
        assert time.monotonic() - start < 0.2
        gate.set()
        assert wait_until(lambda: len(client.sent) == 20)
    finally:
        gate.set()
        link.stop()


def test_link_write_failure_closes_client_and_reconnects():
    import queue

    from ogk_agent.helper.main import _PipeLink

    clients = [FakeClient(fail=True), FakeClient()]
    made = []

    def factory():
        c = clients[len(made)] if len(made) < len(clients) else FakeClient()
        made.append(c)
        return c

    events = queue.Queue()
    link = _PipeLink(events, verify_server=False, client_factory=factory,
                     reconnect_sec=0.05)
    link.start()
    try:
        assert wait_until(lambda: link.connected)
        link.send(b"hello\n")
        assert wait_until(lambda: clients[0].closed.is_set())
        assert wait_until(lambda: len(made) >= 2 and link.connected)
        link.send(b"again\n")
        assert wait_until(lambda: clients[1].sent == [b"again\n"])
        assert drain(events)[:3] == ["connected", "disconnected", "connected"]
    finally:
        link.stop()


def test_link_drops_messages_queued_for_a_dead_connection():
    import queue
    import threading

    from ogk_agent.helper.main import _PipeLink

    gate = threading.Event()
    first = FakeClient(send_gate=gate)
    second = FakeClient()
    made = []

    def factory():
        c = first if not made else second
        made.append(c)
        return c

    events = queue.Queue()
    link = _PipeLink(events, verify_server=False, client_factory=factory,
                     reconnect_sec=0.05)
    link.start()
    try:
        assert wait_until(lambda: link.connected)
        link.send(b"a\n")  # writer blocks on this one
        link.send(b"stale\n")
        first.close()  # connection dies while "stale" is still queued
        assert wait_until(lambda: len(made) == 2 and link.connected)
        gate.set()
        link.send(b"fresh\n")
        assert wait_until(lambda: second.sent == [b"fresh\n"])
        assert b"stale\n" not in first.sent
    finally:
        gate.set()
        link.stop()


def test_link_send_without_connection_raises():
    import queue

    import pytest as _pytest

    from ogk_agent.helper.main import _PipeLink

    link = _PipeLink(queue.Queue(), verify_server=False)
    with _pytest.raises(ConnectionError):
        link.send(b"x\n")


# --- tray calls and shutdown never stall the Tk thread -----------------------------

class SlowIcon:
    def __init__(self, gate):
        self.gate = gate
        self.calls = []
        self.title = None
        self.stopped = False

    def notify(self, text, title=None):
        self.gate.wait(10)
        self.calls.append(("notify", text))

    def update_menu(self):
        self.calls.append(("menu", self.title))

    def stop(self):
        self.stopped = True


def test_tray_calls_do_not_block_caller():
    import threading
    import time

    from ogk_agent.helper.tray import Tray

    gate = threading.Event()
    icon = SlowIcon(gate)
    tray = Tray(icon=icon)
    start = time.monotonic()
    tray.notify("a")
    tray.set_tooltip("OGK — còn lại: 01:00")
    tray.notify("b")
    assert time.monotonic() - start < 0.1
    gate.set()
    assert wait_until(lambda: len(icon.calls) == 3)
    assert icon.calls == [("notify", "a"), ("menu", "OGK — còn lại: 01:00"), ("notify", "b")]
    tray.stop()
    assert icon.stopped


def test_teardown_runs_every_step_even_if_one_fails():
    from ogk_agent.helper.main import _teardown

    done = []

    def boom():
        raise RuntimeError("pipe stop failed")

    _teardown([("pipe", boom), ("tray", lambda: done.append("tray")),
               ("tk", lambda: done.append("tk"))])
    assert done == ["tray", "tk"]


def test_logs_to_rotating_file_without_console(tmp_path, monkeypatch):
    import logging
    from logging.handlers import RotatingFileHandler

    from ogk_agent.helper import main as helper_main

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setattr(sys, "stderr", None)
    root = logging.getLogger()
    before = list(root.handlers)
    old_level = root.level
    try:
        helper_main._setup_logging()
        added = [h for h in root.handlers if h not in before]
        assert len(added) == 1 and isinstance(added[0], RotatingFileHandler)
        h = added[0]
        assert h.maxBytes == 1024 * 1024 and h.backupCount == 2
        assert Path(h.baseFilename) == tmp_path / "OGK" / "helper.log"
    finally:
        for h in root.handlers[:]:
            if h not in before:
                root.removeHandler(h)
                h.close()
        root.setLevel(old_level)


# --- hung lock window: no ghosting, and liveness only from the Tk thread ------------

def test_disable_ghosting_calls_user32():
    from ogk_agent.helper.main import _disable_ghosting

    calls = []

    class User32:
        def DisableProcessWindowsGhosting(self):
            calls.append("ghosting-off")

    _disable_ghosting(User32())
    assert calls == ["ghosting-off"]


def test_disable_ghosting_never_raises():
    from ogk_agent.helper.main import _disable_ghosting

    class Broken:
        def DisableProcessWindowsGhosting(self):
            raise OSError("no user32")

    _disable_ghosting(Broken())


def test_ghosting_disabled_before_first_tk_window(monkeypatch):
    import tkinter

    from ogk_agent.helper import main as helper_main

    order = []
    monkeypatch.setattr(helper_main, "_setup_logging", lambda: None)
    monkeypatch.setattr(helper_main, "_disable_ghosting",
                        lambda user32=None: order.append("ghosting-off"))

    def no_tk(*_a, **_k):
        order.append("tk")
        raise RuntimeError("stop before any window")

    monkeypatch.setattr(tkinter, "Tk", no_tk)
    with pytest.raises(RuntimeError):
        helper_main.run(["--dev-demo"])
    assert order == ["ghosting-off", "tk"]


def test_link_sends_nothing_by_itself():
    """Reports are the liveness signal: they must come only from the Tk timer, so the
    pipe threads never write anything on their own (a hung Tk loop goes silent)."""
    import queue
    import time

    from ogk_agent.helper.main import _PipeLink

    client = FakeClient()
    link = _PipeLink(queue.Queue(), verify_server=False, client_factory=lambda: client,
                     reconnect_sec=0.05)
    link.start()
    try:
        assert wait_until(lambda: link.connected)
        time.sleep(0.3)
        assert client.sent == []
    finally:
        link.stop()


def test_helper_shows_blocked_notice():
    ctl, ui, _ = make_controller()
    ctl.on_message({"v": 1, "type": "blocked", "app": "game.exe"})
    assert ui.named("show_blocked") == [("show_blocked", "game.exe", None, False)]


def test_helper_passes_block_reason_to_the_notice():
    ctl, ui, _ = make_controller()
    ctl.on_message({"v": 1, "type": "blocked", "app": "x.exe", "category": "social", "by_hash": True})
    assert ui.named("show_blocked") == [("show_blocked", "x.exe", "social", True)]
    ctl.on_message({"v": 1, "type": "blocked", "app": "y.exe", "category": "nonsense"})
    assert len(ui.named("show_blocked")) == 1


@pytest.mark.parametrize("app", [None, "", 5, "x" * 261])
def test_helper_ignores_malformed_blocked(app):
    ctl, ui, _ = make_controller()
    ctl.on_message({"v": 1, "type": "blocked", "app": app})
    assert ui.named("show_blocked") == []


def test_helper_shows_today_data():
    ctl, ui, _ = make_controller()
    data = {"v": 1, "type": "today", "ok": True, "total_sec": 60, "blocked": 0, "apps": [], "domains": [], "audit": []}
    ctl.on_message(data)
    assert ui.named("show_today") == [("show_today", {"ok": True, "total_sec": 60, "blocked": 0, "apps": [], "domains": [], "audit": []})]


def test_helper_ignores_malformed_today():
    ctl, ui, _ = make_controller()
    ctl.on_message({"v": 1, "type": "today", "ok": True, "total_sec": -5})
    assert ui.named("show_today") == []


def test_helper_requests_today_over_the_pipe():
    ctl, ui, sent = make_controller()
    ctl.request_today()
    assert sent and sent[-1]['type'] == 'view_today'


def test_helper_sends_a_child_request_over_the_pipe():
    ctl, ui, sent = make_controller()
    assert ctl.send_request("extend_time", 20, "bài tập") is True
    assert sent[-1]["type"] == "child_request"
    assert (sent[-1]["kind"], sent[-1]["minutes"], sent[-1]["message"]) == ("extend_time", 20, "bài tập")
    ctl.send_request("unblock_mistake", None, "trang học bị chặn")
    assert "minutes" not in sent[-1] and sent[-1]["kind"] == "unblock_mistake"


def test_state_feeds_the_countdown_clock():
    ctl, ui, _ = make_controller()
    ctl.on_message({"type": "state", "mode": "allowed", "remaining_sec": 600})
    assert ui.named("set_remaining")[-1] == ("set_remaining", "allowed", 600)


def test_helper_shows_blocked_site_notice():
    ctl, ui, _ = make_controller()
    ctl.on_message({"v": 1, "type": "blocked", "app": "facebook.com", "category": "social", "site": True})
    assert ui.named("show_blocked") == [("show_blocked", "facebook.com", "social", False, True)]
