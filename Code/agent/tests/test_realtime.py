"""Realtime command channel: a real local WebSocket server (websockets.sync.server), no mocks of
the protocol. The reconnect sleep is injected so backoff tests run instantly."""
import json
import logging
import ssl
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from conftest import FakeClock
from certs import make_cert
from websockets.sync.server import serve

from ogk_agent.core.clock import TrustedClock
from ogk_agent.net.client import CERT_MISMATCH_MSG, DeviceRevoked, NetworkError, Unenrolled
from ogk_agent.net.pinning import PinMissing, pinned_context
from ogk_agent.net.realtime import RealtimeClient, ws_url
from ogk_agent.store.repo import Device, Store
from ogk_shared.enums import EventType

TOKEN = "access-token-SECRET-1"
# The fake server's own DEBUG logs print request headers; only the client's logs are under test.
_SERVER_LOG = logging.getLogger("tests.fake_ws_server")
_SERVER_LOG.setLevel(logging.WARNING)


@pytest.fixture(autouse=True)
def no_leaked_threads():
    before = set(threading.enumerate())
    yield
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        extra = [t for t in threading.enumerate() if t not in before and t.is_alive()]
        if not extra:
            return
        time.sleep(0.05)
    pytest.fail(f"leaked threads: {extra}")


def _store(tmp_path, url, ca_path=None):
    store = Store(tmp_path / "agent.db")
    store.save_device(Device(
        url, ca_path, 1, 1, TOKEN, "refresh-SECRET", datetime.now(timezone.utc) + timedelta(minutes=15),
        "pubkey", datetime.now(timezone.utc), "active", "kid",
    ))
    return store


class FakeApi:
    """Stands in for ApiClient.ensure_fresh_token (the only ApiClient call RealtimeClient makes)."""

    def __init__(self, store, error=None):
        self.store = store
        self.calls = []
        self.error = error
        self.n = 1

    def ensure_fresh_token(self, rejected=None):
        self.calls.append(rejected)
        if self.error is not None:
            raise self.error
        dev = self.store.get_device()
        if rejected is not None and rejected == dev.access_token:
            self.n += 1
            self.store.update_tokens(f"access-token-SECRET-{self.n}", "refresh-SECRET",
                                     datetime.now(timezone.utc) + timedelta(minutes=15))
        return self.store.get_device().access_token


class FakeServer:
    """One handler per connection, in order (the last one repeats)."""

    def __init__(self, handlers, ssl_context=None):
        self.handlers = list(handlers)
        self.auth: list[str | None] = []
        self.paths: list[str] = []
        self.received: list = []
        self.server = serve(self._handle, "127.0.0.1", 0, ssl=ssl_context, ping_interval=None,
                            close_timeout=1, logger=_SERVER_LOG)
        self.port = self.server.socket.getsockname()[1]
        self.thread = threading.Thread(target=self.server.serve_forever, name="fake-ws")
        self.thread.start()

    def _handle(self, ws):
        self.auth.append(ws.request.headers.get("Authorization"))
        self.paths.append(ws.request.path)
        i = len(self.auth) - 1
        self.handlers[min(i, len(self.handlers) - 1)](self, ws)

    def drain(self, ws):
        """Record every message until the client goes away."""
        try:
            for m in ws:
                self.received.append(json.loads(m))
        except Exception:  # noqa: BLE001
            pass

    def acks(self):
        return [m["id"] for m in self.received if m.get("type") == "ack"]

    def close(self):
        self.server.shutdown()
        self.thread.join(5)


def send_then_drain(*messages):
    def h(srv, ws):
        for m in messages:
            ws.send(m if isinstance(m, (str, bytes)) else json.dumps(m))
        srv.drain(ws)
    return h


def close_with(code):
    def h(srv, ws):
        ws.close(code)
    return h


def cmd(cid, command, payload=None):
    return {"v": 1, "type": "command", "id": cid, "command": command, "payload": payload or {},
            "created_at": "2026-12-07T00:00:00+00:00"}


class Harness:
    def __init__(self, tmp_path, handlers, *, ssl_server=None, ca_path=None, ssl_context=None,
                 api_error=None, scheme="http"):
        self.server = FakeServer(handlers, ssl_server)
        host = "localhost" if scheme == "https" else "127.0.0.1"
        self.store = _store(tmp_path, f"{scheme}://{host}:{self.server.port}", ca_path)
        self.api = FakeApi(self.store, api_error)
        self.tclock = TrustedClock(FakeClock(datetime.now(timezone.utc)), "boot", None)
        self.wake = threading.Event()
        self.stop = threading.Event()
        self.sleeps: list[float] = []
        self.max_sleeps = 50
        self.client = RealtimeClient(self.api, self.store, self.tclock, self.wake,
                                     ssl_context=ssl_context, stop=self.stop, sleep=self._sleep,
                                     rand=lambda: 0.0)
        self.thread = threading.Thread(target=self.client.run, name="rt-under-test")

    def _sleep(self, sec):
        self.sleeps.append(sec)
        if len(self.sleeps) >= self.max_sleeps:
            self.stop.set()
        time.sleep(0.01)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(5)
        assert not self.thread.is_alive(), "realtime client did not stop"
        self.server.close()

    def wait(self, cond, timeout=5.0):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if cond():
                return True
            time.sleep(0.02)
        return False


def test_ws_url():
    assert ws_url("https://h:8443") == "wss://h:8443/ws/device"
    assert ws_url("http://127.0.0.1:8000/") == "ws://127.0.0.1:8000/ws/device"
    assert ws_url("HTTPS://h") == "wss://h/ws/device"


def test_command_applied_and_acked(tmp_path):
    with Harness(tmp_path, [send_then_drain(cmd(7, "extend_minutes", {"minutes": 10}),
                                            cmd(8, "lock_now"))]) as h:
        assert h.wait(lambda: h.server.acks() == [7, 8])
        assert h.server.auth[0] == f"Bearer {TOKEN}"
        assert h.server.paths[0] == "/ws/device"
        today = h.tclock.local_now().date()
        assert h.store.get_usage(today).bonus_sec == 600
        assert h.store.get_state("remote_lock") == "1"
        assert h.store.command_applied("7") and h.store.command_applied("8")
        events = h.store.peek_events()
        assert [(e.type, e.subject) for e in events] == [(EventType.override_granted.value, "extend:10")]
        assert h.wake.is_set()  # new command: the sync loop uploads the event at once
    assert h.server.received[0] == {"v": 1, "type": "ack", "id": 7}


def test_duplicate_command_not_applied_twice(tmp_path):
    with Harness(tmp_path, [send_then_drain(cmd(5, "extend_minutes", {"minutes": 10}),
                                            cmd(5, "extend_minutes", {"minutes": 10}))]) as h:
        assert h.wait(lambda: h.server.acks() == [5, 5])  # a duplicate is still acked
        assert h.store.get_usage(h.tclock.local_now().date()).bonus_sec == 600
        assert len(h.store.peek_events()) == 1


def test_failed_apply_not_acked_and_redelivery_applies(tmp_path, monkeypatch):
    """M4: a command whose apply raises is not acked; the next delivery applies it."""
    import ogk_agent.net.sync as sync_mod
    real = sync_mod.apply_command
    calls = []

    def flaky(store, c, now):
        calls.append(c.id)
        if len(calls) == 1:
            raise RuntimeError("disk full")
        return real(store, c, now)

    monkeypatch.setattr(sync_mod, "apply_command", flaky)
    with Harness(tmp_path, [send_then_drain(cmd(9, "extend_minutes", {"minutes": 10}),
                                            cmd(9, "extend_minutes", {"minutes": 10}))]) as h:
        assert h.wait(lambda: h.server.acks() == [9])
        assert calls == [9, 9]
        assert h.store.get_usage(h.tclock.local_now().date()).bonus_sec == 600
        assert h.store.command_applied("9")
    assert h.server.acks() == [9]  # the failed first delivery was never acked


def test_policy_changed_sets_wake(tmp_path):
    with Harness(tmp_path, [send_then_drain({"v": 1, "type": "policy_changed", "version": 4})]) as h:
        assert h.wake.wait(5)
        assert h.server.acks() == []


def test_malformed_message_ignored(tmp_path):
    bad = [
        "not json", "[1, 2]", "42", b"\x00binary",
        {"v": 1, "type": "command", "id": "x", "command": "lock_now", "payload": {}},
        {"v": 1, "type": "command", "id": True, "command": "lock_now", "payload": {}},
        {"v": 1, "type": "command", "id": 3},
        {"v": 2, "type": "command", "id": 4, "command": "lock_now", "payload": {}},
        {"v": 1, "type": "something_new"},
        {"type": "policy_changed", "version": 1},
    ]
    with Harness(tmp_path, [send_then_drain(*bad, cmd(9, "extend_minutes", {"minutes": 1}))]) as h:
        assert h.wait(lambda: h.server.acks() == [9])
        assert h.store.get_state("remote_lock") in (None, "0")
        assert not h.store.command_applied("4")
        assert h.store.get_usage(h.tclock.local_now().date()).bonus_sec == 60
        assert len(h.server.auth) == 1  # still the same connection


def test_backoff_sequence_1_2_4_cap_30(tmp_path):
    with Harness(tmp_path, [close_with(1011)]) as h:
        h.max_sleeps = 8
        assert h.wait(lambda: h.stop.is_set(), 10)
    assert h.sleeps[:8] == [1, 2, 4, 8, 16, 30, 30, 30]


def test_backoff_has_jitter_never_above_cap(tmp_path):
    from ogk_agent.net import realtime
    assert realtime.backoff_delay(0, lambda: 0.0) == 1
    assert realtime.backoff_delay(10, lambda: 0.0) == 30
    assert 24 <= realtime.backoff_delay(10, lambda: 0.999) <= 30
    assert realtime.backoff_delay(2, lambda: 0.5) < 4


def test_backoff_resets_after_success(tmp_path):
    def stable_then_close(srv, ws):
        ws.send(json.dumps({"v": 1, "type": "policy_changed", "version": 1}))
        time.sleep(0.2)
        ws.close(1011)

    handlers = [close_with(1011)] * 3 + [stable_then_close, close_with(1011)]
    with Harness(tmp_path, handlers) as h:
        h.max_sleeps = 5
        assert h.wait(lambda: h.stop.is_set(), 10)
    assert h.sleeps[:5] == [1, 2, 4, 1, 2]


def test_close_4000_replaced_backs_off(tmp_path):
    with Harness(tmp_path, [close_with(4000)]) as h:
        h.max_sleeps = 3
        assert h.wait(lambda: h.stop.is_set(), 10)
    assert h.sleeps[:3] == [1, 2, 4]


def test_close_4401_refreshes_token_and_reconnects(tmp_path):
    with Harness(tmp_path, [close_with(4401),
                            send_then_drain(cmd(1, "extend_minutes", {"minutes": 2}))]) as h:
        assert h.wait(lambda: h.server.acks() == [1])
        assert h.server.auth == [f"Bearer {TOKEN}", "Bearer access-token-SECRET-2"]
        assert TOKEN in h.api.calls  # the rejected token was handed over for a refresh
        assert h.sleeps == []  # reconnected at once


def test_close_4401_twice_in_a_row_backs_off(tmp_path):
    with Harness(tmp_path, [close_with(4401)]) as h:
        h.max_sleeps = 2
        assert h.wait(lambda: h.stop.is_set(), 10)
    # 4401 -> refresh + immediate retry; 4401 again -> backoff (no tight loop)
    assert h.sleeps[:2] == [2, 4]
    assert len(h.server.auth) >= 3


def test_close_4401_refresh_network_error_backs_off(tmp_path):
    with Harness(tmp_path, [close_with(4401)]) as h:
        h.max_sleeps = 1

        def fail(rejected=None):
            h.api.calls.append(rejected)
            if rejected is not None:
                raise NetworkError("down")
            return h.store.get_device().access_token

        h.api.ensure_fresh_token = fail
        assert h.wait(lambda: h.stop.is_set(), 10)
    assert h.sleeps[:1] == [1]


def test_close_4403_marks_device_revoked_and_stops(tmp_path):
    with Harness(tmp_path, [close_with(4403)]) as h:
        h.thread.join(5)
        assert not h.thread.is_alive()
        assert not h.stop.is_set()  # the client stopped itself
    assert h.store.get_device().state == "revoked"
    assert len(h.server.auth) == 1
    assert h.sleeps == []


@pytest.mark.parametrize("error, state", [(DeviceRevoked(), "revoked"), (Unenrolled("x"), "unenrolled")])
def test_token_refresh_revoked_or_unenrolled_stops(tmp_path, error, state):
    with Harness(tmp_path, [close_with(1011)], api_error=error) as h:
        h.thread.join(5)
        assert not h.thread.is_alive()
    assert h.store.get_device().state == state
    assert h.server.auth == []


def test_revoked_device_does_not_connect(tmp_path):
    h = Harness(tmp_path, [close_with(1011)])
    h.store.set_device_state("revoked")
    with h:
        h.thread.join(5)
        assert not h.thread.is_alive()
    assert h.server.auth == []


def test_reconnect_after_drop_receives_pending_commands(tmp_path):
    def drop(srv, ws):
        ws.close(1011)

    with Harness(tmp_path, [drop, send_then_drain(cmd(11, "extend_minutes", {"minutes": 3}))]) as h:
        assert h.wait(lambda: h.server.acks() == [11])
        assert h.sleeps == [1]
        assert h.store.get_usage(h.tclock.local_now().date()).bonus_sec == 180


def test_stop_is_honoured_within_about_a_second(tmp_path):
    with Harness(tmp_path, [send_then_drain()]) as h:
        assert h.wait(lambda: len(h.server.auth) == 1)
        time.sleep(0.2)
        t0 = time.monotonic()
        h.stop.set()
        h.thread.join(3)
        assert not h.thread.is_alive()
        assert time.monotonic() - t0 < 2.0


def test_token_never_logged(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    with Harness(tmp_path, [close_with(4401), send_then_drain(cmd(1, "lock_now"))]) as h:
        assert h.wait(lambda: h.server.acks() == [1])
    assert "SECRET" not in caplog.text


def test_https_without_pin_refused(tmp_path):
    store = _store(tmp_path, "https://localhost:1")
    with pytest.raises(PinMissing):
        RealtimeClient(FakeApi(store), store, None, threading.Event(), ssl_context=None,
                       stop=threading.Event())


def test_pinned_wss_end_to_end_and_other_cert_refused(tmp_path, caplog):
    cert, key, _ = make_cert(tmp_path, "server")
    other, _, _ = make_cert(tmp_path, "other")
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(cert, key)

    with Harness(tmp_path, [send_then_drain(cmd(21, "lock_now"))], ssl_server=server_ctx,
                 ca_path=cert, ssl_context=pinned_context(cert), scheme="https") as h:
        assert h.wait(lambda: h.server.acks() == [21])
        assert h.store.get_state("remote_lock") == "1"

    caplog.set_level(logging.DEBUG)
    (tmp_path / "b").mkdir()
    with Harness(tmp_path / "b", [send_then_drain(cmd(22, "lock_now"))], ssl_server=server_ctx,
                 ca_path=other, ssl_context=pinned_context(other), scheme="https") as h:
        h.max_sleeps = 2
        assert h.wait(lambda: h.stop.is_set(), 10)
        assert h.server.auth == []  # the handshake never completed
        assert not h.store.command_applied("22")
    errors = [r for r in caplog.records if r.levelno == logging.ERROR and CERT_MISMATCH_MSG in r.getMessage()]
    assert len(errors) == 2  # once per attempt
    assert "SECRET" not in caplog.text
