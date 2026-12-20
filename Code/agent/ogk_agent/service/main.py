"""The agent run loop shared by the Windows service and ``ogk-agent run-console``."""
from __future__ import annotations

import logging
import logging.handlers
import ssl
import sys
import threading
import time
from typing import Callable

import httpx
import pywintypes

from ogk_agent import acl, paths
from ogk_agent.core.clock import SystemClock, TrustedClock
from ogk_agent.core.enforcer import Mode
from ogk_agent.ipc.pipe_server import PipeServer
from ogk_agent.net.client import ApiClient, make_http
from ogk_agent.net.pinning import (
    PIN_MISSING_MSG, PIN_UNREADABLE_MSG, PinMissing, pinned_context, require_pin,
)
from ogk_agent.net.realtime import RealtimeClient
from ogk_agent.net.sync import Syncer, SyncOutcome
from ogk_shared.enums import EventType

from ogk_agent.core.appblock import configure_trust
from ogk_agent.core.usage import EventDraft
from ogk_agent.service.appblock import AppBlocker
from ogk_agent.ipc.protocol import encode
from ogk_agent.service.childrequests import FAILED as CHILD_REQUEST_OFFLINE
from ogk_agent.service.childrequests import ChildRequests
from ogk_agent.service.today import TodayProvider
from ogk_agent.service.dns import DnsService
from ogk_agent.service.dnsconfig import PowerShellNet
from ogk_agent.service.engine import AgentEngine
from ogk_agent.service.procscan import HashCache, PsutilSource, resolve_owner
from ogk_agent.service.session import WtsSessions
from ogk_agent.store.repo import Store

log = logging.getLogger(__name__)

TICK_SEC = 1.0
SYNC_SEC = 60.0
DEVICE_WAIT_SEC = 5.0
PIPE_RETRY_SEC = 5.0
MAX_TICK_FAILURES = 60
SYNC_JOIN_SEC = 15.0
REALTIME_JOIN_SEC = 3.0

_BOOT_KEY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management\PrefetchParameters"


def setup_logging() -> logging.Handler:
    paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        paths.LOG_DIR / "agent.log", maxBytes=1_000_000, backupCount=5, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    if root.level == logging.NOTSET or root.level > logging.INFO:
        root.setLevel(logging.INFO)
    return handler


def boot_id() -> str:
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, _BOOT_KEY) as k:
            return f"bootid:{winreg.QueryValueEx(k, 'BootId')[0]}"
    except OSError:
        import psutil

        return f"boottime:{int(psutil.boot_time())}"


def start_pipe(pipe, stop: threading.Event, retry_sec: float = PIPE_RETRY_SEC) -> bool:
    """Start the pipe server, retrying while another process holds the name. False if stopped."""
    while not stop.is_set():
        try:
            pipe.start()
            return True
        except pywintypes.error as e:
            log.error("cannot create helper pipe (%s); retrying in %ss", e.strerror, retry_sec)
            stop.wait(retry_sec)
    return False


def _wait_for_device(stop: threading.Event, wait_sec: float):
    logged = False
    while not stop.is_set():
        if paths.DB_PATH.exists():
            store = Store(paths.DB_PATH)
            dev = store.get_device()
            if dev is not None:
                return store, dev
        if not logged:
            log.info("device not enrolled yet; waiting")
            logged = True
        stop.wait(wait_sec)
    return None, None


class _UnpinnedSync:
    """Stands in for the Syncer of an https device without a pinned certificate.

    It never connects; each sync cycle logs the error and the agent keeps enforcing offline.
    Also used when the pinned PEM is missing or unreadable (``message`` says which).
    """

    def __init__(self, message: str = PIN_MISSING_MSG) -> None:
        self.message = message

    def run_once(self) -> SyncOutcome:
        log.error(self.message)
        return SyncOutcome(ok=False)


def _sync_loop(syncer: Syncer | _UnpinnedSync, stop: threading.Event, wake: threading.Event) -> None:
    while not stop.is_set():
        wake.clear()  # a wake-up that arrives during run_once triggers the next run at once
        try:
            out = syncer.run_once()
            if out.revoked or out.unenrolled:
                log.warning("sync: device revoked=%s unenrolled=%s", out.revoked, out.unenrolled)
        except Exception:  # noqa: BLE001
            log.exception("sync failed")
        wake.wait(SYNC_SEC)


def _realtime_loop(client: RealtimeClient) -> None:
    try:
        client.run()
    except Exception:  # noqa: BLE001
        log.exception("realtime channel failed; commands still arrive with the heartbeat")


def start_realtime(api: ApiClient, store: Store, tclock: TrustedClock, wake: threading.Event,
                   stop: threading.Event, device) -> threading.Thread | None:
    """Start the ``ogk-realtime`` WebSocket thread (pinned like the HTTP client); None if it cannot."""
    try:
        pem = require_pin(device.server_url, device.ca_path)
        ctx = pinned_context(pem) if pem is not None else None
        client = RealtimeClient(api, store, tclock, wake, ssl_context=ctx, stop=stop)
    except Exception:  # noqa: BLE001
        log.exception("realtime channel not started; commands still arrive with the heartbeat")
        return None
    t = threading.Thread(target=_realtime_loop, args=(client,), name="ogk-realtime", daemon=True)
    t.start()
    return t


def run_agent(
    stop_event: threading.Event,
    dev: bool,
    http_factory: Callable[[str, str | None], httpx.Client] = make_http,
    wait_sec: float = DEVICE_WAIT_SEC,
    on_sessions: Callable[[WtsSessions], None] | None = None,
) -> None:
    handler = setup_logging()
    try:
        _run(stop_event, dev, http_factory, wait_sec, on_sessions)
    finally:
        logging.getLogger().removeHandler(handler)
        handler.close()


def _run(stop, dev, http_factory, wait_sec, on_sessions) -> None:
    log.info("agent starting (dev=%s)", dev)
    if not dev:
        try:  # before the DB is opened, so new -wal/-shm files inherit the locked-down DACL
            acl.secure_data_dir(paths.DATA_DIR)
        except Exception:  # noqa: BLE001
            log.exception("could not secure data dir")
    store, device = _wait_for_device(stop, wait_sec)
    if store is None:
        log.info("stopped before enrollment")
        return
    clock = SystemClock()
    tclock = TrustedClock(clock, boot_id(), store.get_anchor())
    sessions = WtsSessions(device.windows_user, dev=dev)

    def child_session_id() -> int | None:
        info = sessions.child_session()
        return None if info is None else info.session_id

    # Outside dev the pipe also requires the client to run in the child's session.
    today: list[TodayProvider] = []  # filled once the API client exists (offline: stays empty)
    child_req: list[ChildRequests] = []  # same lifetime as ``today``
    pipe = PipeServer(None if dev else paths.HELPER_EXE, expected_session=child_session_id,
                      on_view_today=lambda: today[0].request() if today else threading.Thread(
                          target=pipe.send, args=(encode("today", ok=False),), daemon=True).start(),
                      on_child_request=lambda kind, minutes, message: child_req[0].submit(kind, minutes, message)
                      if child_req else threading.Thread(
                          target=pipe.send, args=(encode("toast", text=CHILD_REQUEST_OFFLINE),),
                          daemon=True).start())
    if not start_pipe(pipe, stop):
        return
    if on_sessions is not None:
        on_sessions(sessions)
    engine = AgentEngine(store, tclock, clock, sessions, pipe)

    http = None
    api = None
    try:
        require_pin(device.server_url, device.ca_path)  # also for an injected http_factory
        http = http_factory(device.server_url, device.ca_path)
    except PinMissing:
        syncer: Syncer | _UnpinnedSync = _UnpinnedSync()
    except (OSError, ssl.SSLError):  # pinned PEM deleted or corrupt: stay offline, keep enforcing
        log.error(PIN_UNREADABLE_MSG)
        syncer = _UnpinnedSync(PIN_UNREADABLE_MSG)
    else:
        api = ApiClient(http, store)  # shared by both threads (one token refresh at a time)
        syncer = Syncer(api, store, tclock, engine.status)
        today.append(TodayProvider(api.get_json, device.child_id, pipe.send, time.monotonic))
        child_req.append(ChildRequests(
            api, device.child_id, store, pipe.send, pipe.has_client,
            emit=engine.emit, now=tclock.now))
    wake = threading.Event()
    sync_thread = threading.Thread(
        target=_sync_loop, args=(syncer, stop, wake), name="ogk-sync", daemon=True
    )
    sync_thread.start()
    configure_trust({sys.executable}, {str(paths.HELPER_EXE.parent)})
    sids, names = resolve_owner(device.windows_user)
    cache = HashCache()
    blocker = AppBlocker(store, PsutilSource(sids, names, cache), cache, pipe, engine.emit,
                         tclock.now, time.monotonic, suspended=lambda: engine.monitoring_suspended)
    appblock_thread = threading.Thread(target=blocker.run, args=(stop,), name="ogk-appblock", daemon=True)
    appblock_thread.start()
    dns_thread = None
    if not dev:  # dev/run-console never touches the machine's DNS
        dns = DnsService(
            store, PowerShellNet(), paths.DB_DIR / "dns_saved.json",
            lambda kind, name: engine.emit(EventDraft(EventType(kind), tclock.now(), name)),
            suspended=lambda: engine.monitoring_suspended,
            on_block=lambda domain, category: pipe.send(encode("blocked", app=domain, category=category, site=True)),
        )
        dns_thread = threading.Thread(target=dns.run, args=(stop,), name="ogk-dns", daemon=True)
        dns_thread.start()
    if child_req:
        threading.Thread(target=child_req[0].run, args=(stop,), name="ogk-requests", daemon=True).start()
    realtime_thread = None
    if api is None:
        log.error("realtime channel not started: %s", syncer.message)
    else:
        realtime_thread = start_realtime(api, store, tclock, wake, stop, device)

    failures = 0
    last_ack = pipe.lock_ack_at
    try:
        while not stop.is_set():
            try:
                d = engine.tick()
                failures = 0
            except Exception:  # noqa: BLE001
                failures += 1
                log.exception("tick failed (%d consecutive)", failures)
                if failures >= MAX_TICK_FAILURES:
                    log.critical("%d consecutive tick failures; exiting", failures)
                    raise SystemExit(1)
            else:
                ack = pipe.lock_ack_at
                if ack != last_ack:
                    last_ack = ack
                    if d.mode == Mode.LOCKED:
                        wake.set()
            mono = time.monotonic()
            stop.wait(TICK_SEC - (mono % TICK_SEC))
    finally:
        log.info("agent stopping")
        try:
            engine.shutdown()
        except Exception:  # noqa: BLE001
            log.exception("engine shutdown failed")
        pipe.stop()
        stop.set()
        wake.set()
        if realtime_thread is not None:
            realtime_thread.join(REALTIME_JOIN_SEC)
            if realtime_thread.is_alive():
                log.warning("realtime thread did not stop within %ss", REALTIME_JOIN_SEC)
        appblock_thread.join(2)
        if dns_thread is not None:
            dns_thread.join(30)  # restoring DNS runs PowerShell; give it time
        sync_thread.join(SYNC_JOIN_SEC)
        if sync_thread.is_alive():
            log.warning("sync thread did not stop within %ss", SYNC_JOIN_SEC)
        elif http is not None and (realtime_thread is None or not realtime_thread.is_alive()):
            http.close()
