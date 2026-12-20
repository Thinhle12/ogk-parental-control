"""App blocking loop (spec 4): scan the child's processes, kill rule matches, report them."""
from __future__ import annotations

import logging
import queue
import threading
from collections import deque
from collections.abc import Callable
from datetime import datetime

from ogk_shared.enums import EventType
from ogk_shared.policy_schema import AppRule, PolicyRules

from ogk_agent.core.appblock import ProcInfo, Throttle, Verdict, decide_rule, effective_rules
from ogk_agent.core.usage import EventDraft
from ogk_agent.ipc.protocol import encode
from ogk_agent.service.engine import HelperLink
from ogk_agent.service.procscan import HashCache, ProcessSource, kill_tree
from ogk_agent.store.repo import Store

log = logging.getLogger(__name__)

SCAN_SEC = 1.0
HASH_WAIT_SEC = 5.0
HASH_RETRY_SEC = 30.0
MAX_PENDING_NOTICES = 5


class AppBlocker:
    def __init__(
        self,
        store: Store,
        source: ProcessSource,
        cache: HashCache,
        link: HelperLink,
        emit: Callable[[EventDraft], None],
        now: Callable[[], datetime],
        mono: Callable[[], float],
        kill: Callable[[int, float], bool] = kill_tree,
        suspended: Callable[[], bool] = lambda: False,
    ) -> None:
        self._suspended = suspended
        self._store = store
        self._source = source
        self._cache = cache
        self._link = link
        self._emit = emit
        self._now = now
        self._mono = mono
        self._kill = kill
        self._rules: list[AppRule] = []
        self._rules_key: tuple[int, int] | None = None
        self._has_sha = False
        self._event_throttle = Throttle()
        self._notice_throttle = Throttle()
        self._notices: deque[tuple[str, str, bool]] = deque(maxlen=MAX_PENDING_NOTICES)  # app, category, by_hash
        self._first_seen: dict[tuple[int, float], float] = {}
        self._hash_q: queue.Queue[str] = queue.Queue()
        self._queued: set[str] = set()
        self._failed: dict[str, float] = {}

    # --- policy ---------------------------------------------------------------------

    def _load_rules(self) -> bool:
        """Refresh the cached rules; False when there is nothing to enforce."""
        device = self._store.get_device()
        policy = self._store.get_policy()
        if device is None or device.state != "enrolled" or policy is None:
            return False
        key = (policy.policy_id, policy.version)
        if key != self._rules_key:
            self._rules_key = key
            self._rules = []
            try:
                parsed = PolicyRules.model_validate_json(policy.rules_json)
            except ValueError:
                log.error("stored policy is not valid; app control enforces nothing")
            else:
                self._rules, dropped = effective_rules(parsed.app_rules)
                for name in dropped:
                    log.warning("app rule for protected process %s ignored", name)
            self._has_sha = any(r.sha256 for r in self._rules)
        return bool(self._rules)

    # --- hashing (outside the engine tick) -------------------------------------------

    def _want_hash(self, proc: ProcInfo) -> None:
        path = proc.exe_path
        if path and path not in self._queued and not self._recently_failed(path):
            self._queued.add(path)
            self._hash_q.put(path)

    def _recently_failed(self, path: str) -> bool:
        """A failed hash is retried after HASH_RETRY_SEC (transient lock, torn read)."""
        t = self._failed.get(path)
        if t is None:
            return False
        if self._mono() - t >= HASH_RETRY_SEC:
            self._failed.pop(path, None)
            return False
        return True

    def drain_hashes(self) -> None:
        """Hash every queued path (the worker thread loops on this; tests call it directly)."""
        while True:
            try:
                path = self._hash_q.get_nowait()
            except queue.Empty:
                return
            if self._cache.compute(path) is None:
                self._failed[path] = self._mono()
            self._queued.discard(path)

    def _hash_loop(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                path = self._hash_q.get(timeout=0.5)
            except queue.Empty:
                continue
            try:
                if self._cache.compute(path) is None:
                    self._failed[path] = self._mono()
            except Exception:  # noqa: BLE001
                log.exception("hashing failed")
                self._failed[path] = self._mono()
            finally:
                self._queued.discard(path)

    # --- scanning -------------------------------------------------------------------

    def _hash_expected(self, proc: ProcInfo, mono: float) -> bool:
        if not proc.exe_path or self._recently_failed(proc.exe_path):
            return False
        first = self._first_seen.setdefault((proc.pid, proc.create_time), mono)
        return mono - first < HASH_WAIT_SEC

    def scan_once(self) -> list[str]:
        if self._suspended() or not self._load_rules():
            return []
        mono = self._mono()
        procs = self._source.list()
        alive = {(p.pid, p.create_time) for p in procs}
        self._first_seen = {k: v for k, v in self._first_seen.items() if k in alive}
        killed: list[str] = []
        for p in procs:
            if self._has_sha and p.sha256 is None:
                self._want_hash(p)
            verdict, rule = decide_rule(self._rules, p, self._hash_expected(p, mono) if self._has_sha else False)
            if verdict != Verdict.block:
                continue
            if not self._kill(p.pid, p.create_time):
                continue
            app = p.name.lower()
            killed.append(app)
            if self._event_throttle.allow(app, mono):
                self._emit(EventDraft(EventType.blocked_app, self._now(), app))
            if self._notice_throttle.allow(app, mono):
                self._notices.append((app, rule.category, bool(rule.sha256)))
        self._flush_notices()
        return killed

    def _flush_notices(self) -> None:
        if not self._notices or self._link.hello_received_at is None:
            return  # no helper yet: keep the (at most 5 newest) notices
        while self._notices:
            app, category, by_hash = self._notices.popleft()
            self._link.send(encode("blocked", app=app, category=category, by_hash=by_hash))

    def run(self, stop: threading.Event) -> None:
        threading.Thread(target=self._hash_loop, args=(stop,), name="ogk-hash", daemon=True).start()
        while not stop.is_set():
            try:
                self.scan_once()
            except Exception:  # noqa: BLE001 - one bad pass must not end enforcement
                log.exception("app scan failed")
            stop.wait(SCAN_SEC)
