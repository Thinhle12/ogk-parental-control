import ssl as ssl_mod
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from app import clock

from ogk_agent.net.client import (
    ApiClient, ApiError, BatchRejected, DeviceRevoked, NetworkError, Unenrolled, claim, make_http,
)
from ogk_agent.net.policy_verify import verify_and_parse
from ogk_agent.store.repo import Device, Store


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "agent.db")


@pytest.fixture
def enrolled(server, parent, store):
    res = claim(server, parent.new_pairing_code(), "fp-1", "PC")
    store.save_device(Device(
        "https://testserver", None, res.device_id, res.child_id, res.access_token, res.refresh_token,
        res.access_expires_at, res.server_public_key, datetime.now(timezone.utc), "active", "kid",
    ))
    return res


def _event(subject="quota", key="key-00001"):
    return {"idempotency_key": key, "ts": "2026-01-01T12:00:00+00:00", "type": "locked",
            "subject": subject, "duration_sec": None, "policy_id": None}


def test_claim_end_to_end(server, pairing_code):
    res = claim(server, pairing_code, "fp-1", "PC", "Mai", 2014)
    assert res.server_public_key == server.server_pubkey
    assert res.access_token and res.refresh_token and res.access_expires_at.tzinfo is not None


def test_refresh_on_token_expired(server, enrolled, store, monkeypatch):
    real = clock.utcnow
    monkeypatch.setattr(clock, "utcnow", lambda: real() + timedelta(minutes=16))
    old = store.get_device().access_token
    api = ApiClient(server, store)
    assert api.heartbeat(None, 0, "ok").commands == []
    assert store.get_device().access_token != old


def test_revoked_raises(server, parent, enrolled, store):
    parent.revoke(enrolled.device_id)
    with pytest.raises(DeviceRevoked):
        ApiClient(server, store).heartbeat(None, 0, "ok")


def test_refresh_failure_raises_unenrolled(server, enrolled, store, monkeypatch):
    real = clock.utcnow
    monkeypatch.setattr(clock, "utcnow", lambda: real() + timedelta(days=31))
    with pytest.raises(Unenrolled):
        ApiClient(server, store).heartbeat(None, 0, "ok")


def test_undecryptable_token_raises_unenrolled_without_request(tmp_path):
    """M3: a device whose token cannot be decrypted reads as unenrolled; nothing is sent."""
    sent = []
    http = httpx.Client(base_url="http://testserver",
                        transport=httpx.MockTransport(lambda req: sent.append(req) or httpx.Response(500)))
    st = Store(tmp_path / "agent.db")
    st.save_device(Device(
        "http://testserver", None, 7, 3, "", "", datetime.now(timezone.utc) + timedelta(hours=1),
        "pk", datetime.now(timezone.utc), "unenrolled", "kid",
    ))
    api = ApiClient(http, st)
    with pytest.raises(Unenrolled):
        api.heartbeat(None, 0, "ok")
    with pytest.raises(Unenrolled):
        api.ensure_fresh_token()
    assert sent == []


def test_get_policy_404_none_then_verified(server, parent, enrolled, store, post_policy):
    from server_fixtures import default_rules

    api = ApiClient(server, store)
    assert api.get_policy() is None
    post_policy(default_rules())
    env = api.get_policy()
    assert env.version == 1
    assert verify_and_parse(env, server.server_pubkey, None) == default_rules()
    assert api.heartbeat(None, 5, "ok").policy_changed is True


def test_commands_and_ack(server, parent, enrolled, store):
    cid = parent.command(enrolled.device_id, "extend_minutes", {"minutes": 15})
    api = ApiClient(server, store)
    cmds = api.heartbeat(None, 0, "ok").commands
    assert [(c.id, c.type, c.payload) for c in cmds] == [(cid, "extend_minutes", {"minutes": 15})]
    api.ack(cid)


def test_post_events_counts_and_422(server, enrolled, store):
    api = ApiClient(server, store)
    assert api.post_events([_event()]) == 1
    with pytest.raises(BatchRejected):
        api.post_events([_event("a/b", "key-00002")])


def test_api_error_for_other_4xx(server, enrolled, store):
    with pytest.raises(ApiError) as e:
        ApiClient(server, store).ack(99999)
    assert e.value.status == 404


def _mock_client(store_dev, handler):
    return httpx.Client(base_url="https://x", transport=httpx.MockTransport(handler))


def test_last_server_time_from_date_header(store, enrolled):
    def handler(req):
        return httpx.Response(200, json={"policy_version_current": None, "policy_changed": False,
                                         "pending_commands": []},
                              headers={"Date": "Wed, 07 Dec 2026 10:00:00 GMT"})

    api = ApiClient(_mock_client(None, handler), store)
    assert api.last_server_time is None
    api.heartbeat(None, 0, "ok")
    assert api.last_server_time == datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)


def test_network_error(store, enrolled):
    def handler(req):
        raise httpx.ConnectError("down")

    with pytest.raises(NetworkError):
        ApiClient(_mock_client(None, handler), store).heartbeat(None, 0, "ok")


def test_5xx_is_network_error(store, enrolled):
    api = ApiClient(_mock_client(None, lambda r: httpx.Response(503)), store)
    with pytest.raises(NetworkError):
        api.heartbeat(None, 0, "ok")


def test_make_http():
    c = make_http("http://example.test", None)  # dev only
    assert str(c.base_url).startswith("http://example.test") and c.timeout.read == 10
    c.close()


def test_make_http_https_without_pin_refuses(monkeypatch):
    from ogk_agent.net import client as client_mod
    from ogk_agent.net.pinning import PinMissing

    built = []
    monkeypatch.setattr(client_mod.httpx, "Client", lambda *a, **kw: built.append(kw))
    for ca in (None, ""):
        with pytest.raises(PinMissing):
            make_http("https://example.test", ca)
    assert built == []  # no client, so no request can ever leave unpinned


def test_make_http_uses_pinned_context(monkeypatch):
    import ssl

    from ogk_agent.net import client as client_mod

    ctx = ssl.create_default_context()
    seen = []
    monkeypatch.setattr(client_mod, "pinned_context", lambda p: seen.append(p) or ctx)
    real = httpx.Client
    captured = {}

    def spy(*a, **kw):
        captured.update(kw)
        return real(*a, **kw)

    monkeypatch.setattr(client_mod.httpx, "Client", spy)
    c = make_http("https://example.test", r"C:\ProgramData\OGK\pinned_server.pem")
    c.close()
    assert seen == [r"C:\ProgramData\OGK\pinned_server.pem"] and captured["verify"] is ctx
    assert captured["trust_env"] is False  # SSL_CERT_FILE / proxies cannot widen trust


def _cert_failure(req):
    cause = ssl_mod.SSLCertVerificationError(1, "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed")
    raise httpx.ConnectError("[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed") from cause


def test_pinned_cert_mismatch_is_network_error_and_logged(store, enrolled, caplog):
    calls = []

    def handler(req):
        calls.append(req)
        _cert_failure(req)

    with caplog.at_level("ERROR", logger="ogk_agent.net.client"):
        with pytest.raises(NetworkError):
            ApiClient(_mock_client(None, handler), store).heartbeat(None, 0, "ok")
    msgs = [r.getMessage() for r in caplog.records if r.levelname == "ERROR"]
    assert msgs == ["server certificate does not match the pinned certificate"]
    assert len(calls) == 1  # never retried (and never unpinned)
    dev = store.get_device()
    assert dev.access_token not in caplog.text and dev.refresh_token not in caplog.text


def test_plain_network_error_is_not_logged_as_cert_mismatch(store, enrolled, caplog):
    def handler(req):
        raise httpx.ConnectError("down")

    with caplog.at_level("ERROR", logger="ogk_agent.net.client"):
        with pytest.raises(NetworkError):
            ApiClient(_mock_client(None, handler), store).heartbeat(None, 0, "ok")
    assert "pinned" not in caplog.text


def test_claim_cert_mismatch_logged(caplog):
    c = httpx.Client(base_url="https://x", transport=httpx.MockTransport(_cert_failure))
    with caplog.at_level("ERROR", logger="ogk_agent.net.client"):
        with pytest.raises(NetworkError):
            claim(c, "CODE", "fp", "PC")
    assert "server certificate does not match the pinned certificate" in caplog.text
    assert "CODE" not in caplog.text


def test_revoked_device_refresh_raises_device_revoked(server, parent, enrolled, store, monkeypatch):
    parent.revoke(enrolled.device_id)
    real = clock.utcnow
    monkeypatch.setattr(clock, "utcnow", lambda: real() + timedelta(minutes=16))
    with pytest.raises(DeviceRevoked):
        ApiClient(server, store).heartbeat(None, 0, "ok")


def test_malformed_2xx_body_is_network_error(store, enrolled):
    api = ApiClient(_mock_client(None, lambda r: httpx.Response(200, json={"x": 1})), store)
    with pytest.raises(NetworkError):
        api.heartbeat(None, 0, "ok")
    api = ApiClient(_mock_client(None, lambda r: httpx.Response(200, content=b"not json")), store)
    with pytest.raises(NetworkError):
        api.post_events([_event()])


def test_request_error_is_network_error(store, enrolled):
    def handler(req):
        raise httpx.UnsupportedProtocol("bad")

    with pytest.raises(NetworkError):
        ApiClient(_mock_client(None, handler), store).heartbeat(None, 0, "ok")


def test_naive_date_header_treated_as_utc(store, enrolled, monkeypatch):
    import ogk_agent.net.client as c

    monkeypatch.setattr(c, "parsedate_to_datetime", lambda s: datetime(2026, 12, 7, 10, 0))
    api = ApiClient(_mock_client(None, lambda r: httpx.Response(
        200, json={"policy_changed": False, "pending_commands": []}, headers={"Date": "x"})), store)
    api.heartbeat(None, 0, "ok")
    assert api.last_server_time == datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)


def _token_store(tmp_path, expires_in):
    st = Store(tmp_path / "tok.db")
    st.save_device(Device(
        "http://x", None, 1, 1, "acc-1", "ref-1", datetime.now(timezone.utc) + expires_in, "pk",
        datetime.now(timezone.utc), "active", "kid",
    ))
    return st


def _refresh_transport(calls, status=200, error_code="", delay=0.0):
    import json as _json
    import time as _time

    def handler(request):
        calls.append(_json.loads(request.content)["refresh_token"])
        _time.sleep(delay)
        if status != 200:
            return httpx.Response(status, json={"error_code": error_code})
        n = len(calls) + 1
        return httpx.Response(200, json={
            "access_token": f"acc-{n}", "refresh_token": f"ref-{n}",
            "access_expires_at": (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat(),
        })
    return httpx.MockTransport(handler)


def test_ensure_fresh_token_keeps_a_valid_token(tmp_path):
    calls = []
    st = _token_store(tmp_path, timedelta(minutes=10))
    api = ApiClient(httpx.Client(base_url="http://x", transport=_refresh_transport(calls)), st)
    assert api.ensure_fresh_token() == "acc-1"
    assert calls == []


def test_ensure_fresh_token_refreshes_near_expiry(tmp_path):
    calls = []
    st = _token_store(tmp_path, timedelta(seconds=30))
    api = ApiClient(httpx.Client(base_url="http://x", transport=_refresh_transport(calls)), st)
    assert api.ensure_fresh_token() == "acc-2"
    assert calls == ["ref-1"]
    assert st.get_device().refresh_token == "ref-2"


def test_ensure_fresh_token_rejected_token_is_refreshed_once(tmp_path):
    calls = []
    st = _token_store(tmp_path, timedelta(minutes=10))
    api = ApiClient(httpx.Client(base_url="http://x", transport=_refresh_transport(calls)), st)
    assert api.ensure_fresh_token(rejected="acc-1") == "acc-2"
    # a token that was already replaced is not refreshed again
    assert api.ensure_fresh_token(rejected="acc-1") == "acc-2"
    assert calls == ["ref-1"]


def test_ensure_fresh_token_concurrent_refresh_happens_once(tmp_path):
    # The sync and realtime threads share one ApiClient; the server rotates the refresh token, so a
    # second concurrent refresh with the old one would be rejected (-> Unenrolled).
    import threading

    calls = []
    st = _token_store(tmp_path, timedelta(minutes=10))
    api = ApiClient(httpx.Client(base_url="http://x", transport=_refresh_transport(calls, delay=0.2)), st)
    barrier = threading.Barrier(4)
    out, errors = [], []

    def go():
        barrier.wait()
        try:
            out.append(api.ensure_fresh_token(rejected="acc-1"))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=go) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    assert errors == []
    assert calls == ["ref-1"]
    assert out == ["acc-2"] * 4


@pytest.mark.parametrize("error_code, exc", [("DEVICE_REVOKED", DeviceRevoked), ("INVALID_TOKEN", Unenrolled)])
def test_ensure_fresh_token_refresh_rejected(tmp_path, error_code, exc):
    calls = []
    st = _token_store(tmp_path, timedelta(seconds=0))
    api = ApiClient(httpx.Client(base_url="http://x",
                                 transport=_refresh_transport(calls, 401, error_code)), st)
    with pytest.raises(exc):
        api.ensure_fresh_token()


def test_get_json_uses_device_token_and_reads_own_child(server, enrolled, store, http_for=None):
    from ogk_agent.net.client import ApiClient
    api = ApiClient(server, store)
    s = api.get_json(f"/reports/summary?child_id={enrolled.child_id}&range=day")
    assert "top_apps" in s and "blocked_count" in s
    with pytest.raises(ApiError):
        api.get_json(f"/reports/summary?child_id={enrolled.child_id + 99}&range=day")


def test_today_provider_against_real_server(server, enrolled, store):
    import json as _json
    from ogk_agent.net.client import ApiClient
    from ogk_agent.service.today import TodayProvider
    sent = []
    api = ApiClient(server, store)
    TodayProvider(api.get_json, enrolled.child_id, lambda b: sent.append(_json.loads(b)), lambda: 0.0, run_async=False).request()
    assert sent[0]["ok"] is True and sent[0]["type"] == "today"
