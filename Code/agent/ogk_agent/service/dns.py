"""DNS filtering service loop (spec 4.2, 4.6): proxy + guard, only while the device is enrolled."""
from __future__ import annotations

import logging
import socket
import threading
import time
from collections.abc import Callable
from pathlib import Path

from dnslib import DNSRecord
from ogk_shared.policy_schema import PolicyRules

from ogk_agent.service.dnsconfig import CHECK_SEC, DnsGuard, Net
from ogk_agent.service.dnsproxy import PROBE_NAME, DnsConfig, DnsProxy
from ogk_agent.store.repo import Store

log = logging.getLogger(__name__)

CONFIG_TTL_SEC = 3.0


class DnsService:
    def __init__(self, store: Store, net: Net, state_path: Path, emit: Callable[[str, str], None],
                 port: int = 53, interval: float = CHECK_SEC,
                 suspended: Callable[[], bool] = lambda: False,
                 on_block: Callable[[str, str | None], None] | None = None) -> None:
        self._on_block = on_block
        self._suspended = suspended
        self._store = store
        self._interval = interval
        self._want_port = port
        self.port = 0
        self._ups: list[tuple[str, int]] = []
        self._proxy = DnsProxy(self.config, lambda: self._ups, emit, port=port, on_block=on_block)
        self._guard = DnsGuard(net, state_path, self._probe)
        self._running = False
        self._cfg_key = None
        self._cfg = DnsConfig([], True)
        self._cfg_cache: tuple[float, DnsConfig | None] = (float('-inf'), None)

    # --- policy view ------------------------------------------------------------------

    def _enrolled(self) -> bool:
        d = self._store.get_device()
        return d is not None and d.state == "enrolled"

    def config(self) -> DnsConfig | None:
        """Cached for CONFIG_TTL_SEC: the store involves DPAPI and SQLite, too heavy per query."""
        if self._suspended():
            return None  # no tray icon: forward every query untouched, report nothing
        now = time.monotonic()
        ts, value = self._cfg_cache
        if now - ts < CONFIG_TTL_SEC:
            return value
        value = self._load_config()
        self._cfg_cache = (now, value)  # one assignment: readers never see a half-updated pair
        return value

    def _load_config(self) -> DnsConfig | None:
        if not self._enrolled():
            return None
        policy = self._store.get_policy()
        if policy is None:
            return DnsConfig([], True)
        key = (policy.policy_id, policy.version)
        if key != self._cfg_key:
            try:
                rules = PolicyRules.model_validate_json(policy.rules_json)
                cfg = DnsConfig(rules.domain_rules, rules.safe_search_enforced, frozenset(rules.blocked_categories))
            except ValueError:
                log.error("stored policy is not valid; DNS filter uses defaults")
                cfg = DnsConfig([], True)
            self._cfg, self._cfg_key = cfg, key
        return self._cfg

    # --- loop -------------------------------------------------------------------------

    def _probe(self) -> bool:
        try:
            raw = DNSRecord.question(PROBE_NAME).send("127.0.0.1", self._proxy.port, timeout=2)
            return any(str(r.rdata) == "127.0.0.1" for r in DNSRecord.parse(raw).rr)
        except (OSError, socket.timeout, ValueError, Exception):  # noqa: BLE001 - any failure = not healthy
            return False

    def _start_proxy(self) -> bool:
        try:
            self._ups = self._guard.upstream_servers()
            self._proxy.start()
        except OSError as e:
            log.error("DNS proxy cannot listen on 127.0.0.1:%s (%s); DNS left unchanged", self._want_port, e)
            return False
        self.port = self._proxy.port
        self._running = True
        return True

    def _step(self) -> None:
        if not self._enrolled():
            if self._running:
                self._stop_proxy()
            if self._guard.state_path.exists():  # only touch the network if we ever changed it
                self._guard.restore()
            return
        if not self._running and not self._start_proxy():
            self._guard.restore()  # e.g. killed earlier with DNS at 127.0.0.1 and the port now busy
            return
        self._guard.use_v6 = self._proxy.has_v6
        self._guard.check()
        self._ups = self._guard.upstream_servers()
        if self._guard.degraded:  # the proxy stopped answering: rebuild it, the next pass re-applies
            self._stop_proxy()

    def _stop_proxy(self) -> None:
        self._proxy.stop()
        self._running = False
        self._proxy = DnsProxy(self.config, lambda: self._ups, self._proxy._emit, port=self._want_port,
                               on_block=self._on_block)

    def run(self, stop: threading.Event) -> None:
        try:
            while not stop.is_set():
                try:
                    self._step()
                except Exception:  # noqa: BLE001
                    log.exception("dns service pass failed")
                stop.wait(self._interval)
        finally:
            try:
                if self._guard.state_path.exists():
                    self._guard.restore()
            except Exception:  # noqa: BLE001
                log.exception("dns restore on shutdown failed")
            if self._running:
                self._proxy.stop()
