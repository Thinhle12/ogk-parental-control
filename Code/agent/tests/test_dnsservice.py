import json
import socket
import threading
import time

from dnslib import QTYPE, DNSRecord

from ogk_agent.service.dns import DnsService
from ogk_agent.service.dnsproxy import PROBE_NAME
from ogk_agent.store.repo import StoredPolicy
from test_dnsconfig import FakeNet, ad
from test_appblock_service import FakeStore, rules_json


def make(tmp_path, state="enrolled", policy=None, port=0, net=None):
    store = FakeStore(state, policy)
    net = net or FakeNet([ad(1)])
    events = []
    svc = DnsService(store, net, tmp_path / "s.json", lambda k, s: events.append((k, s)), port=port, interval=0.05)
    return svc, store, net, events


def run(svc):
    stop = threading.Event()
    t = threading.Thread(target=svc.run, args=(stop,), daemon=True)
    t.start()
    return stop, t


def wait(cond, timeout=5):
    end = time.time() + timeout
    while time.time() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_enrolled_starts_proxy_points_dns_and_restores_on_stop(tmp_path):
    svc, _, net, _ = make(tmp_path)
    stop, t = run(svc)
    assert wait(lambda: net.rows[0]["servers"] == ["127.0.0.1"])
    r = DNSRecord.parse(DNSRecord.question(PROBE_NAME).send("127.0.0.1", svc.port, timeout=2))
    assert str(r.rr[0].rdata) == "127.0.0.1"
    stop.set()
    t.join(5)
    assert net.rows[0]["servers"] == ["192.168.1.1"] and not t.is_alive()


def test_not_enrolled_never_touches_dns(tmp_path):
    svc, _, net, _ = make(tmp_path, state="revoked")
    stop, t = run(svc)
    time.sleep(0.3)
    stop.set()
    t.join(5)
    assert net.calls == [] and svc.port == 0


def test_revoked_later_restores_dns(tmp_path):
    svc, store, net, _ = make(tmp_path)
    stop, t = run(svc)
    assert wait(lambda: net.rows[0]["servers"] == ["127.0.0.1"])
    store.device.state = "revoked"
    assert wait(lambda: net.rows[0]["servers"] == ["192.168.1.1"])
    stop.set()
    t.join(5)


def test_port_in_use_leaves_dns_alone_and_retries(tmp_path):
    blocker = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    blocker.bind(("127.0.0.1", 0))
    port = blocker.getsockname()[1]
    svc, _, net, _ = make(tmp_path, port=port)
    stop, t = run(svc)
    time.sleep(0.3)
    assert net.calls == []
    blocker.close()
    assert wait(lambda: net.rows[0]["servers"] == ["127.0.0.1"])
    stop.set()
    t.join(5)


def test_blocked_domain_event_and_policy_rules_applied(tmp_path):
    pol = StoredPolicy(1, 1, rules_json([]).replace('"domain_rules": []', '"domain_rules": [{"domain":"example.org","action":"block","category":"uncategorized"}]'), "sig")
    svc, _, net, events = make(tmp_path, policy=pol)
    stop, t = run(svc)
    assert wait(lambda: svc.port != 0 and net.rows[0]["servers"] == ["127.0.0.1"])
    r = DNSRecord.parse(DNSRecord.question("www.example.org").send("127.0.0.1", svc.port, timeout=2))
    assert [str(x.rdata) for x in r.rr] == ["0.0.0.0"] and events == [("blocked_domain", "example.org")]
    stop.set()
    t.join(5)


def test_bad_policy_json_falls_back_to_defaults(tmp_path):
    svc, *_ = make(tmp_path, policy=StoredPolicy(1, 1, "{nope", "sig"))
    assert svc.config().rules == [] and svc.config().safe_search is True


def test_stale_loopback_with_busy_port_is_repaired(tmp_path):
    blocker = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    blocker.bind(("127.0.0.1", 0))
    port = blocker.getsockname()[1]
    net = FakeNet([ad(1)])
    from ogk_agent.service.dnsconfig import DnsGuard
    DnsGuard(net, tmp_path / "s.json", probe=lambda: True).apply()  # previous run died after applying
    assert net.rows[0]["servers"] == ["127.0.0.1"]
    svc, _, _, _ = make(tmp_path, port=port, net=net)
    stop, t = run(svc)
    assert wait(lambda: net.rows[0]["servers"] == ["192.168.1.1"])
    stop.set()
    t.join(5)
    blocker.close()


def test_proxy_is_rebuilt_when_it_stops_answering(tmp_path):
    svc, _, net, _ = make(tmp_path)
    stop, t = run(svc)
    assert wait(lambda: net.rows[0]["servers"] == ["127.0.0.1"])
    old = svc._proxy
    old.stop()  # simulate a dead proxy: probe fails, guard restores, service rebuilds
    assert wait(lambda: svc._proxy is not old and svc._running and net.rows[0]["servers"] == ["127.0.0.1"], 10)
    r = DNSRecord.parse(DNSRecord.question(PROBE_NAME).send("127.0.0.1", svc.port, timeout=2))
    assert str(r.rr[0].rdata) == "127.0.0.1"
    stop.set()
    t.join(5)


def test_suspended_dns_has_no_filter_config_so_queries_are_forwarded_unreported(tmp_path):
    svc, *_ = make(tmp_path, policy=StoredPolicy(1, 1, rules_json([]), "sig"))
    assert svc.config() is not None
    off = [True]
    svc._suspended = lambda: off[0]
    assert svc.config() is None  # DnsProxy forwards without blocking, SafeSearch or events
    off[0] = False
    assert svc.config() is not None
