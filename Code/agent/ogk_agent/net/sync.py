"""Periodic sync: heartbeat, policy pinning, idempotent commands, batched event upload."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, time, timedelta

from ogk_shared.enums import EventType

from ogk_agent.core.clock import TrustedClock
from ogk_agent.core.usage import EventDraft
from ogk_agent.net.client import (
    ApiClient, ApiError, BatchRejected, DeviceRevoked, NetworkError, PendingCommand, Unenrolled,
)
from ogk_agent.net.policy_verify import PolicyRejected, verify_and_parse
from ogk_agent.store.repo import Store, StoredPolicy

log = logging.getLogger(__name__)

BATCH = 500
# Serializes mark + apply (+ un-mark on failure) across the sync and realtime threads, so a
# concurrent duplicate never sees "already applied" for a command whose apply is still failing.
_APPLY_LOCK = threading.Lock()


@dataclass
class SyncOutcome:
    ok: bool = False
    policy_updated: bool = False
    events_sent: int = 0
    revoked: bool = False
    unenrolled: bool = False


def apply_command(store: Store, cmd: PendingCommand, local_now: datetime) -> list[EventDraft]:
    today = local_now.date()
    if cmd.type == "lock_now":
        store.set_state("remote_lock", "1")
        store.set_override(today, None)
        # No event here: the engine's LOCKED transition emits the one `locked` event.
        return []
    if cmd.type == "unlock":
        store.set_state("remote_lock", "0")
        until = datetime.combine(today + timedelta(days=1), time(0), tzinfo=local_now.tzinfo)
        store.set_override(today, until)
        return [EventDraft(EventType.override_granted, local_now, "unlock")]
    if cmd.type == "cancel_unlock":
        # Back to the policy: no unlock override, no remote lock and no minutes added today
        # (quota/schedule decide again).
        store.set_state("remote_lock", "0")
        store.set_override(today, None)
        store.clear_bonus(today)
        return []
    if cmd.type == "extend_minutes":
        minutes = cmd.payload.get("minutes") if isinstance(cmd.payload, dict) else None
        if not isinstance(minutes, int) or isinstance(minutes, bool) or minutes <= 0:
            log.warning("extend_minutes command %s has invalid payload; ignored", cmd.id)
            return []
        store.add_bonus(today, minutes * 60)
        return [EventDraft(EventType.override_granted, local_now, f"extend:{minutes}")]
    if cmd.type == "erase_cache":
        store.erase_cache()
        return []
    log.warning("unknown command type %r (id %s) ignored", cmd.type, cmd.id)
    return []


def process_command(store: Store, tclock: TrustedClock, cmd: PendingCommand) -> bool:
    """Apply ``cmd`` exactly once per command id, whichever channel delivered it.

    The heartbeat (sync thread) and the WebSocket (realtime thread) may deliver the same command;
    ``mark_command_applied`` is a single INSERT OR IGNORE, so exactly one caller wins. Returns
    True if the command was new, False for a duplicate id. The caller acks it either way.

    If applying raises, the mark is removed and the exception propagates: the caller must NOT
    ack, so the server delivers the command again (heartbeat or WebSocket reconnect).
    """
    cid = str(cmd.id)
    with _APPLY_LOCK:
        if not store.mark_command_applied(cid):
            return False
        try:
            drafts = apply_command(store, cmd, tclock.local_now())
            pol = store.get_policy()
            dev = store.get_device()
            for d in drafts:
                store.enqueue(d, dev.device_id, pol.policy_id if pol else None)
        except Exception:
            log.warning("failed to apply command id=%s type=%s; not acked, will be redelivered",
                        cmd.id, cmd.type, exc_info=True)
            store.unmark_command_applied(cid)
            raise
    return True


class Syncer:
    def __init__(self, api: ApiClient, store: Store, tclock: TrustedClock, status_fn: Callable[[], str]):
        self._api = api
        self._store = store
        self._tclock = tclock
        self._status_fn = status_fn

    def run_once(self) -> SyncOutcome:
        out = SyncOutcome()
        try:
            self._run(out)
        except NetworkError:
            out.ok = False
        except DeviceRevoked:
            self._store.set_device_state("revoked")
            out.ok, out.revoked = False, True
        except Unenrolled:
            self._store.set_device_state("unenrolled")
            out.ok, out.unenrolled = False, True
        return out

    def _run(self, out: SyncOutcome) -> None:
        store, api, tclock = self._store, self._api, self._tclock
        pending_status = store.get_state("last_status", "") or ""
        policy = store.get_policy()
        used = int(store.get_usage(tclock.local_now().date()).used_sec)
        status = pending_status or self._status_fn()
        hb = api.heartbeat(policy.version if policy else None, used, status)
        if pending_status:
            store.set_state("last_status", "")
        if api.last_server_time is not None:
            tclock.sync(api.last_server_time)
        store.set_state("last_successful_sync_at", tclock.now().isoformat())

        # Commands are delivered once by the server: process them before anything that may fail.
        self._process_commands(hb.commands)

        fetch_failed = False
        if hb.policy_changed or policy is None:
            try:
                out.policy_updated = self._fetch_policy(policy)
            except NetworkError:
                fetch_failed = True
        # No tray icon: nothing but the heartbeat (which carries the status) goes to the server.
        out.events_sent = 0 if self._status_fn() == "tray_unavailable" else self._upload()
        out.ok = not fetch_failed

    def _fetch_policy(self, current: StoredPolicy | None) -> bool:
        env = self._api.get_policy()
        if env is None:
            return False
        dev = self._store.get_device()
        try:
            verify_and_parse(env, dev.server_pubkey_b64, current.version if current else None)
        except PolicyRejected as e:
            log.warning("policy v%s rejected: %s", env.version, e.reason)
            self._store.set_state("last_status", "policy_rejected")
            return False
        if current is not None and env.version == current.version:
            return False
        self._store.save_policy(StoredPolicy(env.policy_id, env.version, env.rules_json, env.signature))
        return True

    def _process_commands(self, commands: list[PendingCommand]) -> None:
        for cmd in commands:
            try:
                process_command(self._store, self._tclock, cmd)
            except Exception:  # noqa: BLE001 - logged in process_command; no ack -> redelivered
                continue
            try:
                self._api.ack(cmd.id)
            except (NetworkError, ApiError) as exc:
                log.warning("ack failed for command id=%s: %s", cmd.id, exc)

    def _upload(self) -> int:
        store = self._store
        store.trim_queue(self._tclock.now())
        sent = 0
        while True:
            batch = store.peek_events(BATCH)
            if not batch:
                return sent
            sent += self._send(batch)

    def _send(self, batch) -> int:
        try:
            self._api.post_events([e.to_api() for e in batch])
        except BatchRejected:
            if len(batch) == 1:
                log.warning("dropping rejected event type=%s seq=%s", batch[0].type.value, batch[0].seq)
                self._store.delete_events([batch[0].seq])
                return 0
            mid = len(batch) // 2
            return self._send(batch[:mid]) + self._send(batch[mid:])
        self._store.delete_events([e.seq for e in batch])
        return len(batch)
