"""Session helper entry point (spec 5.3).

``python -m ogk_agent.helper.main [--dev | --dev-demo]``

Threads: tkinter owns the main thread and never blocks on I/O. The pipe reader
and writer are daemon threads (messages in through a queue polled with
``root.after``, messages out through a queue). pystray runs its own thread, and
tray calls go through a worker thread. All decisions live in
:class:`HelperController` (no GUI code). The ``__main__`` path ends with
``os._exit`` so pystray's non-daemon thread can never keep the process alive.
"""

from __future__ import annotations

import argparse
import logging
import os
import queue
import sys
import threading
from collections.abc import Callable
from datetime import datetime, time, timedelta

from ogk_agent import __version__
from ogk_agent.core.clock import LOCAL_TZ
from ogk_agent.helper.overlay import format_lock_text
from ogk_agent.helper.tray import STARTUP_TOAST, format_status
from ogk_agent.ipc.protocol import ProtocolError, encode, validate_blocked, validate_today

log = logging.getLogger(__name__)

RECONNECT_SEC = 2
REPORT_EVERY_MS = 5000
POLL_EVERY_MS = 100
_MODES = {"allowed", "warning", "grace", "locked", "not_enforcing"}


def _int_or_none(value) -> int | None:
    return value if type(value) is int else None


class HelperController:
    """Turns pipe messages into UI calls and replies; no GUI or I/O of its own.

    ``ui`` needs: show_lock(title, body), hide_lock(), show_grace(sec), hide_grace(),
    show_warning(minutes), set_tooltip(text), notify(text), quit().
    ``send(bytes)`` may raise ConnectionError/OSError; failures are swallowed because
    the pipe thread notices the broken pipe and reconnects.
    """

    def __init__(self, ui, send: Callable[[bytes], None], *, pid: int, session_id: int,
                 version: str) -> None:
        self._ui = ui
        self._send_raw = send
        self._hello = {"pid": pid, "session_id": session_id, "helper_version": version}
        self._connected = False
        self._tray_ready = False
        self._hello_sent = False
        self._lock_text: tuple[str, str] | None = None  # visible lock screen
        self._lock_acked = False  # acked on the current connection
        self._grace_visible = False
        self._tooltip: str | None = None

    # --- outgoing ------------------------------------------------------------------

    def _send(self, msg_type: str, **fields) -> bool:
        try:
            self._send_raw(encode(msg_type, **fields))
            return True
        except (ConnectionError, OSError) as exc:
            log.debug("pipe send %s failed: %s", msg_type, exc)
            return False

    def _maybe_hello(self) -> None:
        if not (self._connected and self._tray_ready) or self._hello_sent:
            return
        # The lock ack waits for the first locked ``state`` on this connection, so
        # the service sees it after it has (re)started its lock episode.
        self._hello_sent = self._send("hello", **self._hello)

    def _ack_lock_if_needed(self) -> None:
        if self._lock_text is not None and not self._lock_acked and self._hello_sent:
            self._lock_acked = self._send("ack", what="lock_shown")

    def send_report(self, idle_sec: int, fg_process: str | None) -> None:
        if self._hello_sent:
            self._send("report", idle_sec=idle_sec, fg_process=fg_process)

    # --- lifecycle -----------------------------------------------------------------

    def on_tray_ready(self) -> None:
        if self._tray_ready:
            return
        self._tray_ready = True
        self._ui.notify(STARTUP_TOAST)
        self._maybe_hello()

    def on_connected(self) -> None:
        self._connected = True
        self._hello_sent = False
        self._lock_acked = False  # a (re)connected service needs a fresh ack
        self._maybe_hello()

    def on_disconnected(self) -> None:
        # Keep every window as last known: losing the pipe must not unlock.
        self._connected = False
        self._hello_sent = False

    # --- incoming ------------------------------------------------------------------

    def on_message(self, msg: dict) -> None:
        handler = {
            "state": self._on_state,
            "warn": self._on_warn,
            "toast": self._on_toast,
            "blocked": self._on_blocked,
            "today": self._on_today,
            "shutdown": lambda _m: self._ui.quit(),
        }.get(msg.get("type"))
        if handler is not None:
            handler(msg)

    def _on_state(self, msg: dict) -> None:
        mode = msg.get("mode")
        if mode not in _MODES:
            log.warning("state with unknown mode ignored: %r", mode)
            return
        remaining = _int_or_none(msg.get("remaining_sec"))
        tooltip = format_status(mode, remaining)
        self._ui.set_remaining(mode, remaining)
        if tooltip != self._tooltip:
            self._tooltip = tooltip
            self._ui.set_tooltip(tooltip)

        if mode == "locked":
            self._hide_grace()
            text = format_lock_text(
                msg.get("lock_reason"),
                _int_or_none(msg.get("policy_version")),
                msg.get("next_allowed_at") if isinstance(msg.get("next_allowed_at"), str) else None,
            )
            if text != self._lock_text:
                self._ui.show_lock(*text)
                self._lock_text = text
                self._lock_acked = False
            self._ack_lock_if_needed()
            return

        if self._lock_text is not None:
            self._ui.hide_lock()
            self._lock_text = None
            self._lock_acked = False
        if mode == "grace" and remaining is not None:
            self._ui.show_grace(remaining)
            self._grace_visible = True
        else:
            self._hide_grace()

    def _hide_grace(self) -> None:
        if self._grace_visible:
            self._ui.hide_grace()
            self._grace_visible = False

    def _on_warn(self, msg: dict) -> None:
        minutes = _int_or_none(msg.get("minutes"))
        if minutes is None or minutes <= 0:
            log.warning("warn with invalid minutes ignored: %r", msg.get("minutes"))
            return
        self._ui.show_warning(minutes)
        if self._hello_sent:
            self._send("ack", what="warn_shown")

    def request_today(self) -> None:
        """The child asked for 'Hôm nay em đã dùng gì' (tray menu): ask the service for the data."""
        self._send("view_today")

    def send_request(self, kind: str, minutes: int | None, message: str) -> bool:
        """The child filled in the form on the 'today' screen: the service files it with the parent."""
        fields = {"kind": kind, "message": message}
        if minutes is not None:
            fields["minutes"] = minutes
        return self._send("child_request", **fields)

    def _on_today(self, msg: dict) -> None:
        try:
            data = validate_today(msg)
        except ProtocolError:
            log.warning("malformed today message ignored")
            return
        self._ui.show_today(data)

    def _on_blocked(self, msg: dict) -> None:
        try:
            app, category, by_hash = validate_blocked(msg)
        except ProtocolError:
            log.warning("malformed blocked message ignored")
            return
        if msg.get("site") is True:
            self._ui.show_blocked(app, category, by_hash, True)
        else:
            self._ui.show_blocked(app, category, by_hash)

    def _on_toast(self, msg: dict) -> None:
        text = msg.get("text")
        if isinstance(text, str) and text:
            self._ui.notify(text)


# --- GUI / pipe glue (not unit-tested: needs a desktop and a service) --------------

class _TkUI:
    def __init__(self, root, overlay, tray) -> None:
        self._root = root
        self._overlay = overlay
        self._tray = tray

    def show_lock(self, title: str, body: str) -> None:
        self._overlay.show_lock(title, body)

    def hide_lock(self) -> None:
        self._overlay.hide_lock()

    def show_grace(self, seconds_left: int) -> None:
        self._overlay.show_grace(seconds_left)

    def hide_grace(self) -> None:
        self._overlay.hide_grace()

    def show_warning(self, minutes: int) -> None:
        self._overlay.show_warning(minutes)

    def show_blocked(self, app: str, category: str | None, by_hash: bool, site: bool = False) -> None:
        self._overlay.show_blocked(app, category, by_hash, site)

    def show_today(self, data: dict) -> None:
        self._overlay.show_today(data)

    def set_tooltip(self, text: str) -> None:
        self._tray.set_tooltip(text)

    def set_remaining(self, mode: str | None, remaining_sec: int | None) -> None:
        self._overlay.set_remaining(mode, remaining_sec)

    def notify(self, text: str) -> None:
        self._tray.notify(text)

    def quit(self) -> None:
        self._root.quit()


class _PipeLink:
    """Keeps a PipeClient connected in background threads.

    Reader thread: connects (retrying every ``reconnect_sec``) and puts
    ``("connected",)``, ``("message", msg)`` and ``("disconnected",)`` on ``events``.
    Writer thread: drains the outgoing queue, so ``send`` never blocks the caller (the
    Tk thread). A failed or timed-out write closes the connection (a cancelled
    byte-mode write may have broken the line framing); messages still queued for a
    dead connection are dropped, and the controller re-sends hello / acks after the
    reconnect.
    """

    _STOP = object()

    def __init__(self, events: queue.Queue, verify_server: bool, *,
                 client_factory: Callable[[], object] | None = None,
                 reconnect_sec: float = RECONNECT_SEC) -> None:
        self._events = events
        self._verify = verify_server
        self._factory = client_factory or self._default_client
        self._reconnect_sec = reconnect_sec
        self._stop = threading.Event()
        self._lock = threading.Lock()  # guards _client / _conn_id
        self._client = None
        self._conn_id = 0
        self._out: queue.Queue = queue.Queue()
        self._reader = threading.Thread(target=self._read_loop, name="ogk-pipe-read",
                                        daemon=True)
        self._writer = threading.Thread(target=self._write_loop, name="ogk-pipe-write",
                                        daemon=True)

    def _default_client(self):
        from ogk_agent.ipc.pipe_client import PipeClient

        return PipeClient(verify_server=self._verify)

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._client is not None

    def start(self) -> None:
        self._writer.start()
        self._reader.start()

    def send(self, data: bytes) -> None:
        """Queue one message for the current connection; never blocks."""
        with self._lock:
            if self._client is None:
                raise ConnectionError("pipe not connected")
            conn_id = self._conn_id
        self._out.put((conn_id, data))

    def stop(self) -> None:
        self._stop.set()
        self._out.put(self._STOP)
        with self._lock:
            client = self._client
        if client is not None:
            client.close()

    def _write_loop(self) -> None:
        while True:
            item = self._out.get()
            if item is self._STOP:
                return
            conn_id, data = item
            with self._lock:
                client = self._client if conn_id == self._conn_id else None
            if client is None:
                continue  # queued for a connection that is gone
            try:
                client.send(data)
            except Exception as exc:  # noqa: BLE001 - any write failure ends the link
                log.warning("pipe write failed, reconnecting: %s", exc)
                client.close()  # the reader sees the close and reconnects

    def _read_loop(self) -> None:
        while not self._stop.is_set():
            client = self._factory()
            try:
                client.connect(timeout_sec=self._reconnect_sec)
            except TimeoutError:
                client.close()
                continue  # connect() already waited reconnect_sec
            except (ConnectionError, OSError) as exc:
                log.warning("pipe connect failed: %s", exc)
                client.close()
                self._stop.wait(self._reconnect_sec)
                continue
            with self._lock:
                # stop() sets the flag before reading _client under this lock, so
                # either it closes this client or we see the flag here.
                stopping = self._stop.is_set()
                if not stopping:
                    self._client = client
                    self._conn_id += 1
            if stopping:
                client.close()
                break
            self._events.put(("connected",))
            try:
                for msg in client.messages():
                    self._events.put(("message", msg))
            except Exception:  # noqa: BLE001 - keep reconnecting whatever happened
                log.exception("pipe reader failed")
            finally:
                with self._lock:
                    self._client = None
                client.close()
                self._events.put(("disconnected",))
            self._stop.wait(self._reconnect_sec)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="ogk-helper", description="OGK session helper")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dev", action="store_true",
                       help="skip the session-0 check on the pipe server")
    group.add_argument("--dev-demo", action="store_true",
                       help="no pipe: show warning, grace and lock screen, then exit")
    return parser.parse_args(argv)


def _session_id() -> int:
    import win32ts

    return win32ts.ProcessIdToSessionId(os.getpid())


def _demo_script() -> list[tuple[int, dict]]:
    """(delay_ms, message) for --dev-demo: warning 10 s, grace 10 s, lock 10 s."""
    tomorrow = datetime.now(LOCAL_TZ).date() + timedelta(days=1)
    next_at = datetime.combine(tomorrow, time(0), tzinfo=LOCAL_TZ).isoformat()
    steps: list[tuple[int, dict]] = []
    t = 500
    steps.append((t, {"type": "warn", "minutes": 10}))
    for i in range(10):
        steps.append((t + i * 1000, {"type": "state", "mode": "warning",
                                     "remaining_sec": 70 - i}))
    t += 10_000
    for i in range(10):
        steps.append((t + i * 1000, {"type": "state", "mode": "grace",
                                     "remaining_sec": 10 - i}))
    t += 10_000
    for i in range(10):
        steps.append((t + i * 1000, {"type": "state", "mode": "locked", "remaining_sec": 0,
                                     "lock_reason": "quota", "policy_version": 1,
                                     "next_allowed_at": next_at}))
    t += 10_000
    steps.append((t, {"type": "shutdown"}))
    return steps


_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
LOG_MAX_BYTES = 1024 * 1024
LOG_BACKUPS = 2  # helper.log + 2 rotated files = 3 x 1 MB
EXIT_WATCHDOG_SEC = 5


def helper_log_path() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "OGK", "helper.log")


def _setup_logging() -> None:
    """stderr when there is a console; a rotating file under pythonw / the packaged exe."""
    if sys.stderr is not None:
        logging.basicConfig(level=logging.INFO, format=_LOG_FORMAT)
        return
    from logging.handlers import RotatingFileHandler

    path = helper_log_path()
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=LOG_MAX_BYTES,
                                      backupCount=LOG_BACKUPS, encoding="utf-8")
    except OSError:
        return  # no log rather than no helper
    handler.setFormatter(logging.Formatter(_LOG_FORMAT))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)


def _teardown(steps: list[tuple[str, Callable[[], None]]]) -> None:
    """Run every step even if earlier ones fail."""
    for name, step in steps:
        try:
            step()
        except Exception:  # noqa: BLE001
            log.exception("teardown step %s failed", name)


def _disable_ghosting(user32=None) -> None:
    """Stop Windows from replacing a hung lock window with a movable "ghost" copy.

    Must run before the first window is created. Windows only; never raises.
    """
    try:
        if user32 is None:
            if sys.platform != "win32":
                return
            import ctypes

            user32 = ctypes.windll.user32
        user32.DisableProcessWindowsGhosting()
    except Exception:  # noqa: BLE001
        log.exception("DisableProcessWindowsGhosting failed")


def run(argv: list[str] | None = None, *, exit_watchdog_sec: float | None = None) -> int:
    """Run the helper until ``shutdown``; returns the exit code.

    ``exit_watchdog_sec``: once teardown starts, force ``os._exit(0)`` if the process
    is still alive after this many seconds (used by ``__main__``; tests leave it off).
    """
    args = parse_args(argv)
    _setup_logging()

    import tkinter as tk

    from ogk_agent.helper.foreground import foreground_exe
    from ogk_agent.helper.idle import idle_seconds
    from ogk_agent.helper.overlay import Overlay
    from ogk_agent.helper.tray import Tray

    _disable_ghosting()  # before the first Tk window
    root = tk.Tk()
    root.withdraw()
    overlay = Overlay(root)
    events: queue.Queue = queue.Queue()
    tray = None
    link = None
    try:
        tray = Tray(on_open_today=lambda: events.put(("open_today",)))
        ui = _TkUI(root, overlay, tray)
        if args.dev_demo:
            send: Callable[[bytes], None] = lambda _b: None  # noqa: E731
        else:
            link = _PipeLink(events, verify_server=not args.dev)
            send = link.send
        ctl = HelperController(ui, send, pid=os.getpid(), session_id=_session_id(),
                               version=__version__)
        overlay.on_request = ctl.send_request

        def pump() -> None:
            try:
                while True:
                    event = events.get_nowait()
                    kind = event[0]
                    if kind == "message":
                        ctl.on_message(event[1])
                    elif kind == "connected":
                        ctl.on_connected()
                    elif kind == "disconnected":
                        ctl.on_disconnected()
                    elif kind == "tray_ready":
                        ctl.on_tray_ready()
                    elif kind == "open_today":
                        ctl.request_today()
            except queue.Empty:
                pass
            except Exception:  # noqa: BLE001 - one bad message must not kill the helper
                log.exception("helper event handling failed")
            root.after(POLL_EVERY_MS, pump)

        # Reports are the service's liveness signal: they come only from this Tk
        # timer (the pipe threads never write on their own), so if the Tk loop
        # hangs, reports stop and the service treats the helper as stale.
        def report() -> None:
            try:
                ctl.send_report(idle_seconds(), foreground_exe())
            except Exception:  # noqa: BLE001
                log.exception("report failed")
            root.after(REPORT_EVERY_MS, report)

        tray.start(lambda: events.put(("tray_ready",)))
        if link is not None:
            link.start()  # connection events arrive via the queue
        else:
            ctl.on_connected()
            for delay, msg in _demo_script():
                root.after(delay, lambda m=msg: events.put(("message", m)))

        root.after(POLL_EVERY_MS, pump)
        root.after(REPORT_EVERY_MS, report)
        root.mainloop()
    finally:
        if exit_watchdog_sec is not None:
            watchdog = threading.Timer(exit_watchdog_sec, os._exit, args=(0,))
            watchdog.daemon = True
            watchdog.start()
        steps: list[tuple[str, Callable[[], None]]] = []
        if link is not None:
            steps.append(("pipe", link.stop))
        if tray is not None:
            steps.append(("tray", tray.stop))
        steps += [("overlay", overlay.destroy), ("tk", root.destroy)]
        _teardown(steps)
    return 0


def _main() -> None:
    code = 1
    try:
        code = run(exit_watchdog_sec=EXIT_WATCHDOG_SEC)
    except BaseException:
        log.exception("helper crashed")
        raise
    finally:
        logging.shutdown()
        # pystray's message-loop thread is not a daemon: never wait for it.
        os._exit(code)


if __name__ == "__main__":
    _main()
