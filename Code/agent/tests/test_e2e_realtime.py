"""End to end over a real socket: uvicorn + TLS (a throw-away self-signed certificate), the real
``enroll`` command (real certificate fetch, ``--cert-sha256`` pinning, DPAPI tokens), the real
ApiClient and the real RealtimeClient. Only the Windows admin / group / ACL checks of ``enroll``
are stubbed. The parent drives the server through its REST API over the same socket.

No heartbeat thread runs here, so a command that arrives can only have come over the WebSocket.
"""
import base64
import contextlib
import os
import socket
import threading
import time

import httpx
import pytest
import uvicorn
from certs import make_cert

from app.config import Settings
from app.main import create_app
from app.tools.cert_fingerprint import fingerprint
from ogk_agent import cli, paths
from ogk_agent.core.clock import SystemClock, TrustedClock
from ogk_agent.net.client import CERT_MISMATCH_MSG, ApiClient, NetworkError, make_http
from ogk_agent.net.pinning import pinned_context, require_pin
from ogk_agent.net.realtime import RealtimeClient
from ogk_agent.service.main import start_realtime
from ogk_agent.store.repo import Store
from server_fixtures import PARENT_PASSWORD

DEADLINE_SEC = 5.0  # spec: a command reaches an online agent in under 5 s
POLL_SEC = 0.02


def _b64_random(n: int) -> str:
    return base64.b64encode(os.urandom(n)).decode("ascii")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _wait_until(cond, timeout: float = DEADLINE_SEC) -> float | None:
    """Poll ``cond`` every 20 ms; seconds it took, or None if it never held within ``timeout``."""
    t0 = time.perf_counter()
    while True:
        if cond():
            return time.perf_counter() - t0
        if time.perf_counter() - t0 > timeout:
            return None
        time.sleep(POLL_SEC)


class RecordingApp:
    """ASGI wrapper: records every HTTP request and WebSocket handshake that reaches the server."""

    def __init__(self, app):
        self.app = app
        self.seen: list[tuple[str, str]] = []

    async def __call__(self, scope, receive, send):
        if scope["type"] in ("http", "websocket"):
            self.seen.append((scope["type"], scope["path"]))
        await self.app(scope, receive, send)


class LiveServer:
    """One app served by a real uvicorn in a thread on a fixed 127.0.0.1 port; restartable with
    another certificate on the same port."""

    def __init__(self, app):
        self.app = app
        self.port = _free_port()
        self.url = f"https://127.0.0.1:{self.port}"  # the certificate SAN has IP 127.0.0.1
        self.recorder: RecordingApp | None = None
        self._server: uvicorn.Server | None = None
        self._thread: threading.Thread | None = None

    def start(self, cert_path: str, key_path: str) -> None:
        self.recorder = RecordingApp(self.app)
        config = uvicorn.Config(
            self.recorder, host="127.0.0.1", port=self.port, ssl_certfile=cert_path,
            ssl_keyfile=key_path, log_level="warning", timeout_graceful_shutdown=5,
        )  # ws="auto" and the default ping settings, as in production
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, name="e2e-uvicorn", daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started:
            if not self._thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("uvicorn did not start")
            time.sleep(0.01)

    def stop(self) -> None:
        if self._thread is None:
            return
        # Let WebSockets the client already closed finish their close handshake first: uvicorn's
        # shutdown raises InvalidState on a socket that is still CLOSING (an upstream race).
        _wait_until(lambda: not any("websockets" in type(c).__module__
                                    for c in list(self._server.server_state.connections)))
        self._server.should_exit = True
        self._thread.join(15)
        assert not self._thread.is_alive(), "uvicorn did not stop"
        self._thread = None

    def connected(self, device_id: int) -> bool:
        return self.app.state.hub.is_connected(device_id)


class Parent:
    """A parent using the REST API over the network (cookie session + CSRF header)."""

    def __init__(self, live: LiveServer, cert_path: str):
        self.http = httpx.Client(base_url=live.url, verify=pinned_context(cert_path), trust_env=False, timeout=10)
        email = "parent@example.com"
        r = self.http.post("/auth/register", json={"email": email, "password": PARENT_PASSWORD})
        assert r.status_code == 201, r.text
        r = self.http.post("/auth/login", json={"email": email, "password": PARENT_PASSWORD})
        assert r.status_code == 200, r.text
        self.http.headers["X-CSRF-Token"] = self.http.cookies.get("csrf_token")
        r = self.http.post("/children", json={"name": "Bin", "birth_year": 2015})
        assert r.status_code == 201, r.text
        self.child_id = r.json()["id"]

    def pairing_code(self) -> str:
        r = self.http.post("/enroll/pairing-codes", json={"child_id": self.child_id})
        assert r.status_code == 201, r.text
        return r.json()["code"]

    def command(self, device_id: int, type_: str, payload: dict | None = None) -> int:
        body = {"device_id": device_id, "type": type_}
        if payload is not None:
            body["payload"] = payload
        r = self.http.post("/commands", json=body)
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def close(self) -> None:
        self.http.close()


class Agent:
    """The enrolled agent's network side, wired as ``service.main`` does it (no engine, no GUI)."""

    def __init__(self):
        self.store = Store(paths.DB_PATH)
        self.device = self.store.get_device()
        self.http = make_http(self.device.server_url, self.device.ca_path)  # pinned
        self.api = ApiClient(self.http, self.store)
        self.tclock = TrustedClock(SystemClock(), "e2e-boot", None)
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread: threading.Thread | None = None

    def start_realtime(self) -> None:
        self.stop = threading.Event()
        self.thread = start_realtime(self.api, self.store, self.tclock, self.wake, self.stop,
                                     self.device)
        assert self.thread is not None

    def stop_realtime(self) -> None:
        sync = getattr(self, "_sync_thread", None)
        if sync is not None:  # a test started the sync loop too: stop it before the clients close
            self.stop.set()
            self.wake.set()
            sync.join(10)
            assert not sync.is_alive(), "sync thread did not stop"
            self._sync_thread = None
        if self.thread is not None:
            self.stop.set()
            self.thread.join(10)
            assert not self.thread.is_alive(), "realtime thread did not stop"
            self.thread = None

    def close(self) -> None:  # idempotent
        self.stop_realtime()
        self.http.close()
        self.store.close()


# -- fixtures -----------------------------------------------------------------------------------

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


@pytest.fixture(autouse=True)
def agent_env(tmp_path, monkeypatch):
    monkeypatch.setenv("OGK_DATA_DIR", str(tmp_path / "agent-data"))
    monkeypatch.setattr(cli, "is_user_admin", lambda: True)
    monkeypatch.setattr(cli, "local_groups", lambda user: ["Users"])
    monkeypatch.setattr(cli, "secure_dirs", lambda: paths.DB_DIR.mkdir(parents=True, exist_ok=True))


@pytest.fixture
def cert_a(tmp_path):
    return make_cert(tmp_path, "server-a")


@pytest.fixture
def cert_b(tmp_path):
    return make_cert(tmp_path, "server-b")


@pytest.fixture
def live(tmp_path, cert_a):
    settings = Settings(
        database_url=f"sqlite:///{tmp_path / 'server.db'}",
        signing_key_b64=_b64_random(32),
        signing_key_file=str(tmp_path / "signing_key.b64"),
        data_key_b64=_b64_random(32),
        data_key_file=str(tmp_path / "data_key.b64"),
        login_rate_limit=1000,
    )
    app = create_app(settings)
    srv = LiveServer(app)
    srv.start(cert_a[0], cert_a[1])
    try:
        yield srv
    finally:
        srv.stop()
        app.state.engine.dispose()


@pytest.fixture
def parent(live, cert_a):
    p = Parent(live, cert_a[0])
    yield p
    p.close()


def _enroll(live: LiveServer, code: str, cert_sha256: str) -> int:
    return cli.main(["enroll", "--server", live.url, "--code", code, "--windows-user", "kid",
                     "--cert-sha256", cert_sha256])


def _fp(cert) -> str:
    with open(cert[0], "rb") as f:
        return fingerprint(f.read())


@pytest.fixture
def agent(live, parent, cert_a):
    assert _enroll(live, parent.pairing_code(), _fp(cert_a)) == 0
    a = Agent()
    yield a
    a.close()


def _connect(live: LiveServer, agent: Agent) -> None:
    agent.start_realtime()
    assert _wait_until(lambda: live.connected(agent.device.device_id)) is not None, \
        "the agent's WebSocket never connected"


def _measure(parent: Parent, agent: Agent, type_: str, payload, cond, label: str) -> float:
    t0 = time.perf_counter()  # just before the parent's REST call
    parent.command(agent.device.device_id, type_, payload)
    elapsed = _wait_until(cond)
    assert elapsed is not None, f"{label} did not reach the agent within {DEADLINE_SEC} s"
    total = time.perf_counter() - t0
    print(f"\n[e2e] {label}: {total:.3f} s from POST /commands to the agent's store")
    assert total < DEADLINE_SEC
    return total


# -- tests --------------------------------------------------------------------------------------

def test_lock_now_reaches_agent_within_5_seconds(live, parent, agent):
    _connect(live, agent)
    _measure(parent, agent, "lock_now", None,
             lambda: agent.store.get_state("remote_lock") == "1", "lock_now")


def test_extend_minutes_reaches_agent_within_5_seconds(live, parent, agent):
    _connect(live, agent)

    def bonus() -> int:
        return agent.store.get_usage(agent.tclock.local_now().date()).bonus_sec

    assert bonus() == 0
    _measure(parent, agent, "extend_minutes", {"minutes": 15}, lambda: bonus() == 15 * 60,
             "extend_minutes")


def test_command_created_while_offline_arrives_after_reconnect(live, parent, agent):
    _connect(live, agent)
    agent.stop_realtime()
    assert _wait_until(lambda: not live.connected(agent.device.device_id)) is not None
    parent.command(agent.device.device_id, "lock_now")  # nobody to push it to
    assert agent.store.get_state("remote_lock") is None

    t0 = time.perf_counter()
    agent.start_realtime()
    elapsed = _wait_until(lambda: agent.store.get_state("remote_lock") == "1")
    assert elapsed is not None, "the queued command was not delivered on reconnect"
    print(f"\n[e2e] queued lock_now after reconnect: {time.perf_counter() - t0:.3f} s")


def test_wrong_fingerprint_enroll_rejected_and_no_token_sent(live, parent, cert_b, capsys):
    code = parent.pairing_code()
    live.recorder.seen.clear()  # the parent's own requests above

    rc = _enroll(live, code, _fp(cert_b))  # the fingerprint of some other certificate

    assert rc != 0
    assert "does not match --cert-sha256" in capsys.readouterr().err
    assert live.recorder.seen == []  # the certificate fetch is a bare TLS handshake
    assert not paths.PINNED_CERT.exists()
    if paths.DB_PATH.exists():
        with contextlib.closing(Store(paths.DB_PATH)) as st:
            assert st.get_device() is None


def test_cert_swap_blocks_connection(live, parent, agent, cert_b):
    # Close the parent's idle keep-alive TLS connection first: uvicorn would otherwise wait for
    # its TLS shutdown until timeout_graceful_shutdown.
    parent.close()
    live.stop()
    live.start(cert_b[0], cert_b[1])  # same host and port, another certificate

    with pytest.raises(NetworkError, match=CERT_MISMATCH_MSG):
        agent.api.heartbeat(None, 0, "ok")

    stop = threading.Event()
    sleeps: list[float] = []

    def sleep(sec: float) -> None:  # no real backoff; three attempts are enough
        sleeps.append(sec)
        if len(sleeps) >= 3:
            stop.set()

    ctx = pinned_context(require_pin(agent.device.server_url, agent.device.ca_path))
    rt = RealtimeClient(agent.api, agent.store, agent.tclock, agent.wake, ssl_context=ctx,
                        stop=stop, sleep=sleep)
    t = threading.Thread(target=rt.run, name="e2e-realtime-swap")
    t.start()
    t.join(15)
    assert not t.is_alive()

    assert len(sleeps) >= 3  # it kept retrying, never with weaker trust
    assert live.recorder.seen == []  # no HTTP request, no WebSocket handshake reached server B
    assert not live.connected(agent.device.device_id)


def test_agent_db_file_has_no_plaintext_token(live, parent, agent):
    _connect(live, agent)  # the socket authenticates, so the stored tokens are the real ones
    dev = agent.store.get_device()
    secrets = [dev.access_token.encode(), dev.refresh_token.encode()]
    agent.close()

    files = [p for p in paths.DB_DIR.iterdir() if p.is_file()]
    assert any(p.name == paths.DB_PATH.name for p in files)
    for p in files:
        data = p.read_bytes()
        for s in secrets:
            assert s not in data, f"a plaintext token is in {p.name}"


# -- F4: a policy change reaches the agent within 60 s ----------------------------------------------

POLICY_DEADLINE_SEC = 60.0  # spec: a dashboard policy change is in force on the child's machine within 60 s


def _start_sync(agent: Agent, sync_sec: float | None = None) -> threading.Thread:
    """The agent's sync thread as ``service.main`` runs it (real Syncer, real HTTPS to the live server)."""
    import ogk_agent.service.main as svc
    from ogk_agent.net.sync import Syncer

    if sync_sec is not None:
        svc.SYNC_SEC = sync_sec
    syncer = Syncer(agent.api, agent.store, agent.tclock, lambda: "ok")
    t = threading.Thread(target=svc._sync_loop, args=(syncer, agent.stop, agent.wake), daemon=True)
    t.start()
    agent._sync_thread = t
    return t


def _policy_version(agent: Agent) -> int:
    p = agent.store.get_policy()
    return p.version if p else 0


def _measure_policy(parent: Parent, agent: Agent, label: str, limit: float) -> float:
    from server_fixtures import default_rules

    t0 = time.perf_counter()
    r = parent.http.post("/policy", json={"child_id": parent.child_id,
                                          "rules": default_rules(daily_quota={"weekday_minutes": 37,
                                                                              "weekend_minutes": 37}).model_dump(mode="json")})
    assert r.status_code == 201, r.text
    want = r.json()["version"]
    elapsed = _wait_until(lambda: _policy_version(agent) == want, timeout=limit + 5)
    assert elapsed is not None, f"policy v{want} never reached the agent"
    total = time.perf_counter() - t0
    print(f"\n[e2e] {label}: policy v{want} in force on the agent {total:.2f} s after POST /policy "
          f"(limit {limit:.0f} s)")
    assert total < limit
    return total


def test_policy_change_reaches_agent_within_60_seconds_with_realtime(live, parent, agent):
    """Normal case: the WebSocket nudges the sync thread, so the new policy arrives in about a second."""
    _connect(live, agent)
    _start_sync(agent)
    assert _wait_until(lambda: agent.store.get_state("last_successful_sync_at") is not None) is not None
    _measure_policy(parent, agent, "policy via realtime", POLICY_DEADLINE_SEC)
    assert agent.store.get_policy().version >= 1


def test_policy_change_reaches_agent_within_the_sync_period_without_realtime(live, parent, agent, monkeypatch):
    """Worst case: no WebSocket, only the periodic sync. The production period must be <= 60 s, and the
    change must arrive within one period (run here with a short period so the test stays fast)."""
    import ogk_agent.service.main as svc

    production_period = svc.SYNC_SEC
    assert production_period <= POLICY_DEADLINE_SEC
    monkeypatch.setattr(svc, "SYNC_SEC", 3.0)
    _start_sync(agent)
    assert _wait_until(lambda: agent.store.get_state("last_successful_sync_at") is not None) is not None
    _measure_policy(parent, agent, f"policy by polling (period 3 s; production {production_period:.0f} s)",
                    3.0 + 2.0)
