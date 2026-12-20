"""Warning / grace / lock windows (tkinter, main thread only).

NT4: the lock screen says why and who set the rule. NT6: it is only a window:
no keyboard hooks, Ctrl+Alt+Del / Win+L / emergency calls keep working.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime

from ogk_agent.core.clock import LOCAL_TZ
from ogk_agent.ipc.protocol import MAX_REQUEST_MESSAGE, MAX_REQUEST_MINUTES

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


_BLOCK_REASON = {
    "game": "Đây là trò chơi, ba mẹ không cho em chơi trên máy này.",
    "entertainment": "Đây là ứng dụng giải trí, ba mẹ không cho em dùng lúc này.",
    "social": "Đây là mạng xã hội, ba mẹ chưa cho em dùng.",
    "restricted": "Ứng dụng này không phù hợp với lứa tuổi của em.",
    "education": "Ba mẹ đã đặt ứng dụng này vào danh sách chặn.",
    "uncategorized": "Ba mẹ đã đặt ứng dụng này vào danh sách chặn.",
}
_BLOCK_REASON_DEFAULT = "Ba mẹ đã đặt ứng dụng này vào danh sách chặn."
_BLOCK_BY_HASH = "OGK nhận ra tệp này dù em đã đổi tên."
BLOCK_HINT = "Nếu em nghĩ chặn nhầm, hãy mở «Hôm nay em đã dùng gì» và gửi lời nhắn cho ba mẹ."


_SITE_REASON = {
    "game": "Đây là trang trò chơi, ba mẹ không cho em chơi trên máy này.",
    "entertainment": "Đây là trang giải trí, ba mẹ không cho em xem lúc này.",
    "social": "Đây là mạng xã hội, ba mẹ chưa cho em dùng.",
    "restricted": "Trang này không phù hợp với lứa tuổi của em.",
}
_SITE_REASON_DEFAULT = "Ba mẹ đã đặt trang này vào danh sách chặn."


def format_site_blocked_text(domain: str, category: str | None = None) -> str:
    """Notice for a blocked website: the browser only shows a connection error, so say why."""
    return "\n".join([f"Trang «{domain}» đã bị chặn, không phải do lỗi mạng.",
                      _SITE_REASON.get(category, _SITE_REASON_DEFAULT), BLOCK_HINT])


def format_blocked_text(app: str, category: str | None = None, by_hash: bool = False,
                        site: bool = False) -> str:
    if site:
        return format_site_blocked_text(app, category)
    """Notice shown when an app is closed: what, why (the rule's group), and what the child can do."""
    lines = [f"Ứng dụng «{app}» đã bị đóng.", _BLOCK_REASON.get(category, _BLOCK_REASON_DEFAULT)]
    if by_hash:
        lines.append(_BLOCK_BY_HASH)
    lines.append(BLOCK_HINT)
    return "\n".join(lines)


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


def format_countdown(mode: str | None, remaining_sec: int | None) -> str:
    """Big clock on the 'today' screen: HH:MM:SS left, or why there is no clock."""
    if mode == "locked":
        return "Máy đang khóa"
    if remaining_sec is None:
        return "Không giới hạn"
    s = max(0, int(remaining_sec))
    return f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"


def parse_request_minutes(text: str) -> int | None:
    """Minutes typed by the child: a whole number from 1 to 240, else None."""
    text = text.strip()
    if not text.isascii() or not text.isdigit():
        return None
    n = int(text)
    return n if 1 <= n <= MAX_REQUEST_MINUTES else None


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
        # (kind, minutes, message) -> sent?  Set by the helper; the form is inert without it.
        self.on_request: Callable[[str, int | None, str], bool] | None = None
        self._mode: str | None = None
        self._remaining: int | None = None
        self._remaining_at = 0.0
        self._clock_label = None
        self._clock_job = None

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
        tk.Label(win, text="Hôm nay em đã dùng gì", bg=_PANEL_BG, font=(_FONT, 16, "bold")).pack(anchor="w", pady=(0, 6))
        tk.Label(win, text="Thời gian còn lại hôm nay", bg=_PANEL_BG, font=(_FONT, 10)).pack(anchor="w")
        self._clock_label = tk.Label(win, bg=_PANEL_BG, fg="#1f6feb", font=(_FONT, 26, "bold"))
        self._clock_label.pack(anchor="w", pady=(0, 8))
        self._tick_clock()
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
        self._request_form(win)
        tk.Button(win, text="Đóng", command=self.hide_today, font=(_FONT, 11), padx=16).pack(pady=(14, 0))
        win.protocol("WM_DELETE_WINDOW", self.hide_today)
        self._today = win

    def _request_form(self, win) -> None:
        """'Em cần gì?': ask the parent for more time, or say that something is blocked by mistake."""
        import tkinter as tk

        tk.Label(win, text="Em cần gì?", bg=_PANEL_BG, font=(_FONT, 12, "bold")).pack(anchor="w", pady=(14, 4))
        minutes = tk.StringVar(value="15")
        note = tk.StringVar()
        status = tk.StringVar()
        row = tk.Frame(win, bg=_PANEL_BG)
        row.pack(anchor="w", fill="x", pady=2)
        tk.Label(row, text="Em xin thêm (phút):", bg=_PANEL_BG, font=(_FONT, 10)).pack(side="left")
        tk.Spinbox(row, from_=1, to=MAX_REQUEST_MINUTES, textvariable=minutes, width=5,
                   font=(_FONT, 10)).pack(side="left", padx=6)
        tk.Label(win, text="Lời nhắn cho ba mẹ:", bg=_PANEL_BG, font=(_FONT, 10)).pack(anchor="w", pady=(6, 0))
        entry = tk.Entry(win, textvariable=note, font=(_FONT, 10), width=52)
        entry.pack(anchor="w", fill="x")

        def send(kind: str) -> None:
            if self.on_request is None:
                status.set("Chưa gửi được yêu cầu.")
                return
            mins = None
            if kind == "extend_time":
                mins = parse_request_minutes(minutes.get())
                if mins is None:
                    status.set(f"Em nhập số phút từ 1 đến {MAX_REQUEST_MINUTES} nhé.")
                    return
            text = note.get().strip()[:MAX_REQUEST_MESSAGE]
            if self.on_request(kind, mins, text):
                note.set("")
                status.set("Đang gửi cho ba mẹ…")
            else:
                status.set("Chưa gửi được yêu cầu. Em thử lại sau nhé.")

        buttons = tk.Frame(win, bg=_PANEL_BG)
        buttons.pack(anchor="w", pady=(6, 0))
        tk.Button(buttons, text="Xin thêm giờ", command=lambda: send("extend_time"),
                  font=(_FONT, 10), padx=10).pack(side="left", padx=(0, 8))
        tk.Button(buttons, text="Trang này bị chặn nhầm", command=lambda: send("unblock_mistake"),
                  font=(_FONT, 10), padx=10).pack(side="left")
        tk.Label(win, textvariable=status, bg=_PANEL_BG, fg="#1f6feb", font=(_FONT, 10),
                 wraplength=440, justify="left").pack(anchor="w", pady=(4, 0))

    def set_remaining(self, mode: str | None, remaining_sec: int | None) -> None:
        """Latest state from the service; the open 'today' clock counts down from it."""
        self._mode, self._remaining, self._remaining_at = mode, remaining_sec, time.monotonic()
        if self._clock_label is not None:
            self._show_clock()

    def _show_clock(self) -> None:
        left = self._remaining
        if left is not None and self._mode != "locked":
            left -= int(time.monotonic() - self._remaining_at)
        try:
            self._clock_label.config(text=format_countdown(self._mode, left))
        except Exception:  # noqa: BLE001 - window may already be gone
            pass

    def _tick_clock(self) -> None:
        if self._clock_label is None:
            return
        self._show_clock()
        self._clock_job = self._root.after(1000, self._tick_clock)

    def hide_today(self) -> None:
        if self._clock_job is not None:
            try:
                self._root.after_cancel(self._clock_job)
            except Exception:  # noqa: BLE001
                pass
        self._clock_job = self._clock_label = None
        if getattr(self, "_today", None) is not None:
            try:
                self._today.destroy()
            except Exception:  # noqa: BLE001 - window may already be gone
                pass
            self._today = None

    def show_blocked(self, app: str, category: str | None = None, by_hash: bool = False,
                     site: bool = False) -> None:
        """Small closable notice (not full-screen); a new one replaces the open one."""
        import tkinter as tk

        self.hide_blocked()
        win = self._panel()
        tk.Label(win, text=format_blocked_text(app, category, by_hash, site), bg=_PANEL_BG, font=(_FONT, 12),
                 padx=20, pady=12, wraplength=380, justify="left").pack()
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
