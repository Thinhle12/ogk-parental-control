import socket
import threading

import pytest
from dnslib import AAAA, CNAME, QTYPE, RR, A, DNSRecord
from ogk_shared.policy_schema import DomainRule

from ogk_agent.service.dnsproxy import PROBE_NAME, DnsConfig, DnsProxy


class FakeUpstream:
    """UDP DNS server: answers A queries with 93.184.216.34 and counts queries."""

    def __init__(self):
        self.no_aaaa = False
        self.truncate = False
        self.stray_first = False
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.queries: list[str] = []
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def _run(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(4096)
            except OSError:
                return
            q = DNSRecord.parse(data)
            name = str(q.q.qname).rstrip(".")
            self.queries.append(name)
            r = q.reply()
            if self.truncate:
                r.header.tc = 1
            if self.stray_first:  # a wrong-id packet from the right address arrives first
                bad = q.reply()
                bad.header.id = (q.header.id + 1) % 65536
                bad.add_answer(RR(q.q.qname, QTYPE.A, rdata=A("6.6.6.6"), ttl=60))
                self.sock.sendto(bad.pack(), addr)
            if q.q.qtype == QTYPE.AAAA and self.no_aaaa:
                pass
            elif q.q.qtype == QTYPE.A:
                r.add_answer(RR(q.q.qname, QTYPE.A, rdata=A("93.184.216.34"), ttl=60))
            elif q.q.qtype == QTYPE.AAAA:
                r.add_answer(RR(q.q.qname, QTYPE.AAAA, rdata=AAAA("2606::1"), ttl=60))
            self.sock.sendto(r.pack(), addr)

    def close(self):
        self.sock.close()


def query(port, name, qtype="A", tcp=False):
    q = DNSRecord.question(name, qtype)
    return DNSRecord.parse(q.send("127.0.0.1", port, tcp=tcp, timeout=3))


@pytest.fixture
def env():
    up = FakeUpstream()
    cfg = {"v": DnsConfig(rules=[], safe_search=True)}
    events: list[tuple[str, str]] = []
    proxy = DnsProxy(lambda: cfg["v"], lambda: [("127.0.0.1", up.port)], lambda k, s: events.append((k, s)), port=0)
    proxy.start()
    yield proxy, up, cfg, events
    proxy.stop()
    up.close()


def test_allowed_name_is_forwarded(env):
    proxy, up, _, events = env
    r = query(proxy.port, "wikipedia.org")
    assert [str(x.rdata) for x in r.rr] == ["93.184.216.34"] and up.queries == ["wikipedia.org"]
    assert events == [("domain_query", "wikipedia.org")]


def test_blocked_name_returns_zero_address_without_upstream(env):
    proxy, up, _, events = env
    r = query(proxy.port, "m.facebook.com")
    assert [str(x.rdata) for x in r.rr] == ["0.0.0.0"] and r.header.rcode == 0
    assert up.queries == [] and events == [("blocked_domain", "facebook.com")]
    r6 = query(proxy.port, "facebook.com", "AAAA")
    assert [str(x.rdata) for x in r6.rr] == ["::"]
    assert query(proxy.port, "facebook.com", "TXT").rr == []


def test_blocked_over_tcp(env):
    proxy, *_ = env
    r = query(proxy.port, "facebook.com", tcp=True)
    assert [str(x.rdata) for x in r.rr] == ["0.0.0.0"]


def test_event_throttled_per_domain(env):
    proxy, _, _, events = env
    for _ in range(5):
        query(proxy.port, "facebook.com")
    query(proxy.port, "discord.com")
    assert events == [("blocked_domain", "facebook.com"), ("blocked_domain", "discord.com")]


def test_policy_rule_blocks_and_allows(env):
    proxy, up, cfg, _ = env
    cfg["v"] = DnsConfig(rules=[DomainRule(domain="example.org", action="block", category="uncategorized"),
                                DomainRule(domain="facebook.com", action="allow", category="social")], safe_search=True)
    assert [str(x.rdata) for x in query(proxy.port, "a.example.org").rr] == ["0.0.0.0"]
    assert [str(x.rdata) for x in query(proxy.port, "facebook.com").rr] == ["93.184.216.34"]


def test_safesearch_cname_and_address(env):
    proxy, up, _, _ = env
    r = query(proxy.port, "www.google.com")
    types = [QTYPE[x.rtype] for x in r.rr]
    assert types[0] == "CNAME" and str(r.rr[0].rdata).rstrip(".") == "forcesafesearch.google.com"
    assert "A" in types and "forcesafesearch.google.com" in up.queries


def test_safesearch_off_forwards_plain(env):
    proxy, up, cfg, _ = env
    cfg["v"] = DnsConfig(rules=[], safe_search=False)
    r = query(proxy.port, "www.google.com")
    assert [QTYPE[x.rtype] for x in r.rr] == ["A"] and up.queries == ["www.google.com"]


def test_not_enrolled_forwards_everything(env):
    proxy, up, cfg, events = env
    cfg["v"] = None
    r = query(proxy.port, "facebook.com")
    assert [str(x.rdata) for x in r.rr] == ["93.184.216.34"] and events == []


def test_probe_name_answers_locally(env):
    proxy, up, _, _ = env
    assert [str(x.rdata) for x in query(proxy.port, PROBE_NAME).rr] == ["127.0.0.1"]
    assert up.queries == []


def test_upstream_fallback_to_second_server(env):
    proxy, up, _, _ = env
    dead = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    dead.bind(("127.0.0.1", 0))
    dead_port = dead.getsockname()[1]
    proxy._upstreams = lambda: [("127.0.0.1", dead_port), ("127.0.0.1", up.port)]
    proxy._timeout = 0.3
    r = query(proxy.port, "wikipedia.org")
    dead.close()
    assert [str(x.rdata) for x in r.rr] == ["93.184.216.34"]


def test_all_upstreams_dead_gives_servfail_not_crash(env):
    proxy, *_ = env
    dead = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    dead.bind(("127.0.0.1", 0))
    proxy._upstreams = lambda: [("127.0.0.1", dead.getsockname()[1])]
    proxy._timeout = 0.2
    r = query(proxy.port, "wikipedia.org")
    dead.close()
    assert r.header.rcode == 2
    assert [str(x.rdata) for x in query(proxy.port, "facebook.com").rr] == ["0.0.0.0"]  # still alive


def test_garbage_packet_does_not_kill_server(env):
    proxy, *_ = env
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.sendto(b"\x00\x01garbage", ("127.0.0.1", proxy.port))
    s.close()
    assert query(proxy.port, "facebook.com").rr


def test_bind_failure_raises_oserror(env):
    proxy, *_ = env
    with pytest.raises(OSError):
        DnsProxy(lambda: None, lambda: [], lambda k, s: None, port=proxy.port).start()


def test_client_that_vanishes_does_not_kill_the_udp_loop(env):
    proxy, *_ = env
    for _ in range(5):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.sendto(DNSRecord.question("facebook.com").pack(), ("127.0.0.1", proxy.port))
        s.close()  # the reply hits a closed port: WinError 10054 on the next recvfrom
    import time
    time.sleep(0.3)
    assert [str(x.rdata) for x in query(proxy.port, "facebook.com").rr] == ["0.0.0.0"]


def test_safesearch_aaaa_never_leaks_real_address(env):
    proxy, up, _, _ = env
    up.no_aaaa = True
    r = query(proxy.port, "www.google.com", "AAAA")
    assert [QTYPE[x.rtype] for x in r.rr] == ["CNAME"]


def test_wrong_transaction_id_reply_is_ignored(env):
    proxy, up, _, _ = env
    up.stray_first = True
    r = query(proxy.port, "wikipedia.org")
    assert [str(x.rdata) for x in r.rr] == ["93.184.216.34"]


def test_truncated_udp_answer_keeps_tc_bit(env):
    proxy, up, _, _ = env
    up.truncate = True
    assert query(proxy.port, "wikipedia.org").header.tc == 1


def test_dead_upstream_is_skipped_during_cooldown(env):
    proxy, up, _, _ = env
    dead = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    dead.bind(("127.0.0.1", 0))
    dp = dead.getsockname()[1]
    proxy._upstreams = lambda: [("127.0.0.1", dp), ("127.0.0.1", up.port)]
    proxy._timeout = 0.3
    assert query(proxy.port, "wikipedia.org").rr
    import time
    t0 = time.monotonic()
    assert query(proxy.port, "wikipedia.org").rr
    dead.close()
    assert time.monotonic() - t0 < 0.25  # second query did not wait for the dead server again


def test_subdomain_flood_of_blocked_name_is_one_event(env):
    proxy, _, _, events = env
    for i in range(20):
        query(proxy.port, f"a{i}.tiktok.com")
    assert events == [("blocked_domain", "tiktok.com")]


def test_allowed_subdomains_share_one_domain_query_per_minute(env):
    proxy, _, _, events = env
    for n in ("vi.wikipedia.org", "en.wikipedia.org", "wikipedia.org"):
        query(proxy.port, n)
    assert events == [("domain_query", "wikipedia.org")]


def test_only_a_and_aaaa_make_domain_query(env):
    proxy, *_ , events = env
    query(proxy.port, "wikipedia.org", "TXT")
    query(proxy.port, "wikipedia.org", "MX")
    assert events == []
    query(proxy.port, "wikipedia.org", "AAAA")
    assert events == [("domain_query", "wikipedia.org")]


def test_probe_local_and_ip_names_make_no_event(env):
    proxy, *_ , events = env
    query(proxy.port, PROBE_NAME)
    query(proxy.port, "printer.local")
    query(proxy.port, "4.3.2.1.in-addr.arpa", "PTR")
    assert events == []


def test_global_cap_30_events_per_minute(env):
    proxy, *_ , events = env
    for i in range(45):
        query(proxy.port, f"site{i}.example")
    assert len(events) == 30


def test_events_carry_no_url_or_path(env):
    proxy, *_ , events = env
    query(proxy.port, "deep.sub.wikipedia.org")
    assert all("/" not in s and ":" not in s for _, s in events)


def test_blocked_domain_is_never_starved_by_domain_query_cap(env):
    proxy, *_ , events = env
    for i in range(45):
        query(proxy.port, f"site{i}.example")
    query(proxy.port, "m.facebook.com")
    assert ("blocked_domain", "facebook.com") in events


def test_blocked_site_notifies_the_child_once_per_throttle_window():
    up = FakeUpstream()
    seen = []
    proxy = DnsProxy(lambda: DnsConfig(rules=[], safe_search=True), lambda: [("127.0.0.1", up.port)],
                     lambda k, s: None, port=0, on_block=lambda d, c: seen.append((d, c)))
    proxy.start()
    try:
        for _ in range(3):
            query(proxy.port, "m.facebook.com")
        query(proxy.port, "wikipedia.org")
        assert seen == [("facebook.com", "social")]
        proxy._on_block = lambda d, c: 1 / 0  # a failing notice must not break the answer
        assert [str(x.rdata) for x in query(proxy.port, "discord.com").rr] == ["0.0.0.0"]
    finally:
        proxy.stop()
        up.close()
