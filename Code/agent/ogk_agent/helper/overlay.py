"""Warning / grace / lock windows (tkinter, main thread only).

NT4: the lock screen says why and who set the rule. NT6: it is only a window:
no keyboard hooks, Ctrl+Alt+Del / Win+L / emergency calls keep working.
"""

from __future__ import annotations

import logging
from datetime import datetime

from ogk_agent.core.clock import LOCAL_TZ

log = logging.getLogger(__name__)

_REASONS = {
    "quota": "Hôm nay em đã dùng hết thời gian",
    "schedule": "Bây giờ ngoài khung giờ được dùng máy",
    "remote": "Phụ huynh đã khóa máy từ xa",
    "offline": "Máy mất kết nối với phụ huynh quá lâu",
}
_DEFAULT_TITLE = "Máy đang bị khóa"
_FONT = "Segoe UI"
_LOCK_BG = "#1f2a44"
_PANEL_BG = "#fff8e1"
_TOPMOST_EVERY_MS = 1000


def _local_hhmm(iso: str) -> str | None:
    try:
        dt = datetime.fromisoformat(iso)
    except (TypeError, ValueError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=LOCAL_TZ)
    return dt.astimezone(LOCAL_TZ).strftime("%H:%M")


def format_lock_text(
    reason: str | None, policy_version: int | None, next_allowed_at: str | None
) -> tuple[str, str]:
    """``(title, body)`` in Vietnamese for the lock screen."""
    title = _REASONS.get(reason, _DEFAULT_TITLE)
    if type(policy_version) is int:
        body = f"Luật do phụ huynh đặt (phiên bản {policy_version})"
    else:
        body = "Luật do phụ huynh đặt"
    if next_allowed_at:
        hhmm = _local_hhmm(next_allowed_at)
        if hhmm:
            body += f"\nĐược dùng lại lúc {hhmm}"
    return title, body


def format_grace_text(seconds_left: int) -> str:
    return f"Máy sẽ khóa sau {max(0, int(seconds_left))} giây — hãy lưu bài"


def format_warning_text(minutes: int) -> str:
    return f"Còn {minutes} phút nữa máy sẽ khóa"


def format_blocked_text(app: str) -> str:
    return f"Ứng dụng «{app}» đang bị chặn theo quy định của phụ huynh."


BLOCKED_NOTICE_MS = 20_000

_ACTION_VI = {
    "policy.create": "đổi quy định dùng máy",
    "command.create": "gửi một lệnh cho máy của em",
    "request.resolve": "trả lời yêu cầu của em",
    "child.erase": "xóa dữ liệu hoạt động của em",
    "device.revoke": "gỡ một máy khỏi tài khoản",
    "enroll.claim": "thêm một máy mới",
}
_ACTOR_VI = {"parent": "Ba mẹ", "system": "Hệ thống", "device": "Máy của em", "child": "Em"}


def _hm(iso: str) -> str:
    from datetime import datetime

    try:
        d = datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone()
        return d.strftime("%H:%M ngày %d/%m")
    except ValueError:
        return ""


def audit_sentence(row: list) -> str:
    """'Ba mẹ đã đổi quy định dùng máy lúc 10:26 ngày 08/12': plain words, no codes."""
    ts, actor, action = row
    what = _ACTION_VI.get(action, "thay đổi một thiết lập")
    who = _ACTOR_VI.get(actor, "Có người")
    when = f" lúc {_hm(ts)}" if _hm(ts) else ""
    return f"{who} đã {what}{when}"


def _dur(sec: int) -> str:
    m = round(sec / 60)
    return f"{m // 60} giờ {m % 60} phút" if m >= 60 else f"{m} phút"


def today_lines(d: dict) -> list[tuple[str, str]]:
    """(icon, text) lines for the child's screen. Pure, so it is tested without Tk."""
    if not d.get("ok"):
        return [("😴", "Chưa lấy được dữ liệu, em thử lại sau nhé.")]
    if d["total_sec"] == 0 and not d["apps"] and not d["domains"]:
        return [("🌱", "Hôm nay em chưa dùng máy.")]
    lines = [("⏰", f"Hôm nay em đã dùng máy {_dur(d['total_sec'])}.")]
    if d["apps"]:
        lines.append(("💻", "Em dùng nhiều nhất: " + ", ".join(f"{n} ({_dur(s)})" for n, s in d["apps"]) + "."))
    if d["domains"]:
        lines.append(("🌐", "Em đã vào các trang: " + ", ".join(n for n, _ in d["domains"]) + "."))
    lines.append(("🚫", f"Có {d['blocked']} lần mở ứng dụng hoặc trang web bị chặn." if d["blocked"] else "Hôm nay không có gì bị chặn."))
    return lines


def monitor_geometry(rect: tuple[int, int, int, int]) -> str:
    """Tk geometry string for a ``(left, top, right, bottom)`` monitor rect."""
    left, top, right, bottom = rect
    return f"{right - left}x{bottom - top}+{left}+{top}"


def monitor_rects() -> list[tuple[int, int, int, int]]:
    """Rects of every display monitor (empty list if enumeration fails)."""
    try:
        import win32api

        return [tuple(r) for _h, _dc, r in win32api.EnumDisplayMonitors(None, None)]
    except Exception:  # noqa: BLE001
        log.exception("EnumDisplayMonitors failed")
        return []


def _no_activate(win) -> None:
    """WS_EX_NOACTIVATE on the Tk wrapper: showing or clicking it keeps focus elsewhere."""
    try:
        import win32con
        import win32gui

        win.update_idletasks()
        hwnd = int(win.wm_frame(), 16)
        style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
        win32gui.SetWindowLong(hwnd, win32con.GWL_EXSTYLE, style | win32con.WS_EX_NOACTIVATE)
    except Exception:  # noqa: BLE001 - cosmetic; the panel still works
        log.exception("could not set WS_EX_NOACTIVATE")


class Overlay:
    """All helper windows; every method must be called on the Tk thread."""

    def __init__(self, root) -> None:
        self._root = root
        self._warning = None
        self._grace = None
        self._grace_label = None
        self._lock_windows: list = []
        self._topmost_job = None

    # --- small topmost panels (do not take focus) -----------------------------

    def _panel(self):
        import tkinter as tk

        win = tk.Toplevel(self._root, bg=_PANEL_BG, highlightthickness=2,
                          highlightbackground="#e0a800")
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.protocol("WM_DELETE_WINDOW", lambda: None)
        win.withdraw()
        _no_activate(win)
        return win

    def _place_bottom_right(self, win, margin: int = 24) -> None:
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        win.geometry(f"{w}x{h}+{sw - w - margin}+{sh - h - margin - 48}")
        win.deiconify()
        win.attributes("-topmost", True)

    def show_warning(self, minutes: int) -> None:
        import tkinter as tk

        self.hide_warning()
        win = self._panel()
        tk.Label(win, text=format_warning_text(minutes), bg=_PANEL_BG,
                 font=(_FONT, 13, "bold"), padx=20, pady=12).pack()
        tk.Button(win, text="Đã hiểu", command=self.hide_warning, font=(_FONT, 11),
                  takefocus=False, padx=16).pack(pady=(0, 12))
        self._warning = win
        self._place_bottom_right(win)

    def show_today(self, data: dict) -> None:
        """A normal, closable window (not full-screen, not topmost for long)."""
        import tkinter as tk

        self.hide_today()
        win = tk.Toplevel(self._root, bg=_PANEL_BG, padx=20, pady=16)
        win.title("Hôm nay em đã dùng gì")
        win.resizable(False, False)
        tk.Label(win, text="Hôm nay em đã dùng gì", bg=_PANEL_BG, font=(_FONT, 16, "bold")).pack(anchor="w", pady=(0, 10))
        for icon, text in today_lines(data):
            row = tk.Frame(win, bg=_PANEL_BG)
            row.pack(anchor="w", pady=3, fill="x")
            tk.Label(row, text=icon, bg=_PANEL_BG, font=("Segoe UI Emoji", 18)).pack(side="left", padx=(0, 10))
            tk.Label(row, text=text, bg=_PANEL_BG, font=(_FONT, 12), wraplength=420, justify="left").pack(side="left")
        if data.get("ok") and data["apps"]:
            top = max(s for _, s in data["apps"]) or 1
            for name, sec in data["apps"]:
                row = tk.Frame(win, bg=_PANEL_BG)
                row.pack(anchor="w", fill="x", pady=1)
                tk.Label(row, text=name, bg=_PANEL_BG, width=22, anchor="w", font=(_FONT, 10)).pack(side="left")
                tk.Frame(row, bg="#1f6feb", width=max(4, int(260 * sec / top)), height=12).pack(side="left")
        if data.get("ok") and data["audit"]:
            tk.Label(win, text="Ai đã đổi quy định của em?", bg=_PANEL_BG, font=(_FONT, 12, "bold")).pack(anchor="w", pady=(12, 4))
            for row in data["audit"]:
                tk.Label(win, text="• " + audit_sentence(row), bg=_PANEL_BG, font=(_FONT, 10), anchor="w", justify="left").pack(anchor="w")
        tk.Button(win, text="Đóng", command=self.hide_today, font=(_FONT, 11), padx=16).pack(pady=(14, 0))
        win.protocol("WM_DELETE_WINDOW", self.hide_today)
        self._today = win

    def hide_today(self) -> None:
        if getattr(self, "_today", None) is not None:
            try:
                self._today.destroy()
            except Exception:  # noqa: BLE001 - window may already be gone
                pass
            self._today = None

    def show_blocked(self, app: str) -> None:
        """Small closable notice (not full-screen); a new one replaces the open one."""
        import tkinter as tk

        self.hide_blocked()
        win = self._panel()
        tk.Label(win, text=format_blocked_text(app), bg=_PANEL_BG, font=(_FONT, 13, "bold"),
                 padx=20, pady=12, wraplength=360).pack()
        tk.Button(win, text="Đã hiểu", command=self.hide_blocked, font=(_FONT, 11),
                  takefocus=False, padx=16).pack(pady=(0, 12))
        win.after(BLOCKED_NOTICE_MS, self.hide_blocked)
        self._blocked = win
        self._place_bottom_right(win)

    def hide_blocked(self) -> None:
        if getattr(self, "_blocked", None) is not None:
            try:
                self._blocked.destroy()
            except Exception:  # noqa: BLE001 - window may already be gone
                pass
            self._blocked = None

    def hide_warning(self) -> None:
        if self._warning is not None:
            self._warning.destroy()
            self._warning = None

    def show_grace(self, seconds_left: int) -> None:
        import tkinter as tk

        text = format_grace_text(seconds_left)
        if self._grace is None:
            self.hide_warning()  # same corner; the countdown supersedes it
            win = self._panel()
            self._grace_label = tk.Label(win, text=text, bg=_PANEL_BG,
                                         font=(_FONT, 13, "bold"), padx=20, pady=16)
            self._grace_label.pack()
            self._grace = win
            self._place_bottom_right(win)
        else:
            self._grace_label.configure(text=text)

    def hide_grace(self) -> None:
        if self._grace is not None:
            self._grace.destroy()
            self._grace = None
            self._grace_label = None

    # --- lock screen -------------------------------------------------------------

    def show_lock(self, title: str, body: str) -> None:
        """Cover every monitor; replaces any lock screen already shown."""
        import tkinter as tk

        self.hide_warning()
        self.hide_grace()
        self.hide_lock()
        rects = monitor_rects() or [
            (0, 0, self._root.winfo_screenwidth(), self._root.winfo_screenheight())
        ]
        for rect in rects:
            win = tk.Toplevel(self._root, bg=_LOCK_BG)
            win.overrideredirect(True)
            win.geometry(monitor_geometry(rect))
            win.attributes("-topmost", True)
            win.protocol("WM_DELETE_WINDOW", lambda: None)
            frame = tk.Frame(win, bg=_LOCK_BG)
            frame.place(relx=0.5, rely=0.5, anchor="center")
            tk.Label(frame, text="Máy đang tạm khóa", fg="#9fb3d9", bg=_LOCK_BG,
                     font=(_FONT, 16)).pack(pady=(0, 12))
            tk.Label(frame, text=title, fg="white", bg=_LOCK_BG,
                     font=(_FONT, 30, "bold"), wraplength=max(400, rect[2] - rect[0] - 200),
                     justify="center").pack(pady=(0, 20))
            tk.Label(frame, text=body, fg="#dfe6f3", bg=_LOCK_BG, font=(_FONT, 16),
                     justify="center").pack()
            self._lock_windows.append(win)
        self._root.update_idletasks()
        self._reassert_topmost()

    def _reassert_topmost(self) -> None:
        for win in self._lock_windows:
            try:
                win.attributes("-topmost", True)
                win.lift()
            except Exception:  # noqa: BLE001 - window may be gone mid-teardown
                pass
        self._topmost_job = self._root.after(_TOPMOST_EVERY_MS, self._reassert_topmost)

    def hide_lock(self) -> None:
        if self._topmost_job is not None:
            self._root.after_cancel(self._topmost_job)
            self._topmost_job = None
        for win in self._lock_windows:
            win.destroy()
        self._lock_windows = []

    def destroy(self) -> None:
        self.hide_warning()
        self.hide_grace()
        self.hide_lock()
