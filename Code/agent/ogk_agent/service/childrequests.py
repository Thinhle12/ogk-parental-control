"""The child's requests to the parent ('Xin thêm giờ', 'Bị chặn nhầm') and the parent's answers."""
from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable
from datetime import datetime

from ogk_agent.core.usage import EventDraft
from ogk_agent.ipc.protocol import ProtocolError, encode
from ogk_shared.enums import EventType
from ogk_agent.net.client import ApiError, DeviceRevoked, NetworkError, Unenrolled

log = logging.getLogger(__name__)

SENT = "Đã gửi yêu cầu cho ba mẹ."
FAILED = "Chưa gửi được yêu cầu. Em thử lại sau nhé."
POLL_SEC = 30.0
STATE_KEY = "child_requests_notified"
KEEP_IDS = 200
MAX_TOAST = 200
_ERRORS = (NetworkError, ApiError, Unenrolled, DeviceRevoked)


def request_text(kind: str, minutes: int | None, message: str) -> str:
    """What the parent reads on the dashboard (the server has no field for the minutes asked)."""
    message = message.strip()
    if kind == "extend_time":
        head = f"Em xin thêm {minutes} phút."
    else:
        head = "Em nghĩ có ứng dụng hoặc trang web bị chặn nhầm."
    return f"{head} {message}".strip()


def answer_text(req: dict) -> str:
    verdict = "Ba mẹ đã đồng ý" if req.get("status") == "approved" else "Ba mẹ chưa đồng ý"
    reply = str(req.get("response_message") or "").strip()
    return f"{verdict}: {reply}"[:MAX_TOAST] if reply else verdict


class ChildRequests:
    """Files the child's requests, and tells the child (toast) when the parent has answered."""

    def __init__(self, api, child_id: int, store, send: Callable[[bytes], None],
                 helper_online: Callable[[], bool],
                 emit: Callable[[EventDraft], None] | None = None,
                 now: Callable[[], datetime] | None = None) -> None:
        self._api = api
        self._emit = emit
        self._now = now
        self._child = int(child_id)
        self._store = store
        self._send = send
        self._online = helper_online
        self._lock = threading.Lock()

    # --- child -> parent ---------------------------------------------------------
    def submit(self, kind: str, minutes: int | None, message: str) -> None:
        """Returns at once; the outcome reaches the child as a toast."""
        threading.Thread(target=self._file, args=(kind, minutes, message),
                         name="ogk-child-request", daemon=True).start()

    def _file(self, kind: str, minutes: int | None, message: str) -> None:
        with self._lock:
            try:
                self._api.create_request(kind, request_text(kind, minutes, message))
            except _ERRORS as e:
                log.info("child request not sent: %s", e)
                self._toast(FAILED)
            else:
                self._record(kind)
                self._toast(SENT)

    def _record(self, kind: str) -> None:
        """Activity log entry for a sent request; the subject is the kind, never the child's note."""
        if self._emit is None or self._now is None:
            return
        try:
            self._emit(EventDraft(EventType.unlock_request, self._now(), kind))
        except Exception:  # noqa: BLE001 - a log entry must not turn a sent request into a failure
            log.exception("could not record the unlock_request event")

    # --- parent -> child ---------------------------------------------------------
    def poll(self) -> None:
        """Toast every answered request once. The first run only records what is already answered."""
        with self._lock:
            try:
                answered = [r for r in self._api.list_requests(self._child)
                            if r.get("status") in ("approved", "denied") and isinstance(r.get("id"), int)]
            except _ERRORS as e:
                log.debug("requests poll failed: %s", e)
                return
            seen = self._load()
            if seen is None:
                self._save([r["id"] for r in answered])
                return
            for req in answered:
                if req["id"] in seen:
                    continue
                if not self._online():
                    return  # nobody to tell: keep it for the next poll
                self._toast(answer_text(req))
                seen.append(req["id"])
                self._save(seen)

    def run(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                self.poll()
            except Exception:  # noqa: BLE001 - a bad poll must not end the loop
                log.exception("requests poll failed")
            stop.wait(POLL_SEC)

    def _load(self) -> list[int] | None:
        raw = self._store.get_state(STATE_KEY)
        if raw is None:
            return None
        try:
            ids = json.loads(raw)
        except ValueError:
            return []
        return [i for i in ids if isinstance(i, int)] if isinstance(ids, list) else []

    def _save(self, ids: list[int]) -> None:
        self._store.set_state(STATE_KEY, json.dumps(ids[-KEEP_IDS:]))

    def _toast(self, text: str) -> None:
        try:
            self._send(encode("toast", text=text))
        except (OSError, ProtocolError) as e:
            log.debug("request reply not sent: %s", e)
