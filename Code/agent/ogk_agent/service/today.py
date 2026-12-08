"""Data for the child's 'Hôm nay em đã dùng gì' screen: the same report the parent sees (spec 4)."""
from __future__ import annotations

import logging
import threading
from collections.abc import Callable

from ogk_agent.ipc.protocol import ProtocolError, encode, validate_today

log = logging.getLogger(__name__)

CACHE_TTL_SEC = 300.0
MAX_ITEMS = 5
NAME_LEN = 60


class TodayProvider:
    """Fetches summary + audit with the device token, caches 5 minutes, answers ``view_today``."""

    def __init__(self, get_json: Callable[[str], dict], child_id: int, send: Callable[[bytes], None],
                 mono: Callable[[], float], run_async: bool = True) -> None:
        self._get = get_json
        self._child = int(child_id)
        self._send = send
        self._mono = mono
        self._async = run_async
        self._cache: tuple[float, dict] | None = None
        self._busy = threading.Lock()

    def request(self) -> None:
        if not self._async:
            self._answer()
        elif self._busy.acquire(blocking=False):
            threading.Thread(target=self._guarded, name="ogk-today", daemon=True).start()
        else:  # a fetch is running: answer now so the child's click is never silent
            threading.Thread(target=self._send_not_ok, name="ogk-today-busy", daemon=True).start()

    def _guarded(self) -> None:
        try:
            self._answer()
        finally:
            self._busy.release()

    def _answer(self) -> None:
        data = self._data()
        try:
            self._send(encode("today", **data))
        except ProtocolError as e:  # e.g. too many wide characters for one pipe line
            log.info("today data too large (%s)", e)
            self._send_not_ok()
        except OSError as e:
            log.debug("today reply not sent: %s", e)

    def _send_not_ok(self) -> None:
        try:
            self._send(encode("today", ok=False))
        except (OSError, ProtocolError) as e:
            log.debug("today reply not sent: %s", e)

    def _data(self) -> dict:
        now = self._mono()
        if self._cache is not None and now - self._cache[0] < CACHE_TTL_SEC:
            return self._cache[1]
        try:
            fresh = self._build()
        except Exception as e:  # noqa: BLE001 - offline, revoked, or a bad reply: fall back
            log.info("today data unavailable (%s)", type(e).__name__)
            return self._cache[1] if self._cache is not None else {"ok": False}
        self._cache = (now, fresh)
        return fresh

    def _build(self) -> dict:
        s = self._get(f"/reports/summary?child_id={self._child}&range=day")
        a = self._get(f"/audit?child_id={self._child}&limit={MAX_ITEMS}")
        out = {
            "ok": True,
            "total_sec": sum(int(b["total_sec"]) for b in s["buckets"]),
            "blocked": int(s["blocked_count"]),
            "apps": [[str(x["subject"])[:NAME_LEN], int(x["total_sec"])] for x in s["top_apps"][:MAX_ITEMS]],
            "domains": [[str(x["subject"])[:NAME_LEN], int(x["count"])] for x in s["top_domains"][:MAX_ITEMS]],
            "audit": [[str(x["created_at"])[:40], str(x["actor_type"])[:20], str(x["action"])[:NAME_LEN]]
                      for x in a["items"][:MAX_ITEMS]],
        }
        validate_today(out)  # never forward something the helper would reject
        return out
