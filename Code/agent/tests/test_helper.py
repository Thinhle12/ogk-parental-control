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
