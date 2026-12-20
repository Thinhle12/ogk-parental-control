"""Local DNS proxy (spec 4.2): block, SafeSearch, forward. Only the blocked domain is ever reported."""
from __future__ import annotations

import logging
import socket
import struct
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

from dnslib import AAAA, CNAME, QTYPE, RCODE, RR, A, DNSError, DNSRecord
from ogk_shared.policy_schema import DomainRule

from ogk_agent.core.appblock import Throttle
from ogk_agent.core.domainname import second_level
from ogk_agent.core.dnscategories import DEFAULT_BLOCKED_CATEGORIES
from ogk_agent.core.dnsfilter import Decision, category_of, decide_domain, normalize, safesearch_target

log = logging.getLogger(__name__)

PROBE_NAME = "ogk-probe.ogk.invalid"
BLOCK_TTL = 60
SAFE_CACHE_MAX_SEC = 300
MAX_UDP_QUERY = 512
MAX_TCP_QUERY = 4096
UPSTREAM_COOLDOWN_SEC = 30.0
MAX_EVENTS_PER_MIN = 30


@dataclass
class DnsConfig:
    rules: list[DomainRule]
    safe_search: bool
    blocked_categories: frozenset[str] = DEFAULT_BLOCKED_CATEGORIES


Upstreams = Callable[[], list[tuple[str, int]]]


class DnsProxy:
    def __init__(self, get_config: Callable[[], DnsConfig | None], upstreams: Upstreams,
                 emit: Callable[[str, str], None], port: int = 53, timeout: float = 2.0,
                 on_block: Callable[[str, str | None], None] | None = None) -> None:
        self._on_block = on_block
        self._get_config = get_config
        self._upstreams = upstreams
        self._emit = emit
        self._want_port = port
        self.port = port
        self._timeout = timeout
        self._throttle = Throttle(30.0)
        self._query_throttle = Throttle(60.0)
        self._recent: list[float] = []  # emission times, for the global cap
        self._throttle_lock = threading.Lock()
        self._cache: dict[tuple[str, int], tuple[float, list]] = {}
        self._cache_lock = threading.Lock()
        self._stop = threading.Event()
        self._socks: list[tuple[socket.socket, socket.socket]] = []
        self.has_v6 = False
        self._cooldown: dict[tuple[str, int], float] = {}
        self._pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="ogk-dns")
        self._threads: list[threading.Thread] = []

    # --- lifecycle ------------------------------------------------------------------

    def start(self) -> None:
        udp, tcp = _bind_pair("127.0.0.1", self._want_port)
        self.port = udp.getsockname()[1]
        self._socks = [(udp, tcp)]
        try:  # IPv6 loopback is best effort; the guard only points IPv6 DNS at us when this worked
            self._socks.append(_bind_pair("::1", self.port))
            self.has_v6 = True
        except OSError:
            self.has_v6 = False
        for u, t in self._socks:
            for target, sock in ((self._udp_loop, u), (self._tcp_loop, t)):
                th = threading.Thread(target=target, args=(sock,), name=f"ogk-{target.__name__}", daemon=True)
                th.start()
                self._threads.append(th)

    def stop(self) -> None:
        self._stop.set()
        for u, t in self._socks:
            for s in (u, t):
                try:
                    s.close()
                except OSError:
                    pass
        for th in self._threads:
            th.join(2)
        self._pool.shutdown(wait=False, cancel_futures=True)

    # --- transports -----------------------------------------------------------------

    def _alive(self, sock: socket.socket) -> bool:
        """After a recv/accept OSError: keep serving unless we are stopping (Windows raises
        WinError 10054 on a UDP socket when an earlier reply hit a closed client port)."""
        if self._stop.is_set() or sock.fileno() == -1:
            return False
        time.sleep(0.01)
        return True

    def _udp_loop(self, sock: socket.socket) -> None:
        while not self._stop.is_set():
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                if self._alive(sock):
                    continue
                return
            if len(data) <= MAX_UDP_QUERY:
                try:
                    self._pool.submit(self._serve_udp, sock, data, addr)
                except RuntimeError:
                    return

    def _serve_udp(self, sock: socket.socket, data: bytes, addr) -> None:
        try:
            reply = self.handle(data)
            if reply is not None:
                sock.sendto(reply, addr)
        except OSError:
            pass  # the client went away
        except Exception:  # noqa: BLE001 - one bad packet must not end the service
            log.exception("dns udp query failed")

    def _tcp_loop(self, sock: socket.socket) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = sock.accept()
            except socket.timeout:
                continue
            except OSError:
                if self._alive(sock):
                    continue
                return
            try:
                self._pool.submit(self._serve_tcp, conn)
            except RuntimeError:
                conn.close()
                return

    def _serve_tcp(self, conn: socket.socket) -> None:
        try:
            conn.settimeout(5)
            hdr = _recv_exact(conn, 2)
            (n,) = struct.unpack("!H", hdr)
            if not 0 < n <= MAX_TCP_QUERY:
                return
            reply = self.handle(_recv_exact(conn, n), tcp=True)
            if reply is not None:
                conn.sendall(struct.pack("!H", len(reply)) + reply)
        except (OSError, struct.error):
            pass
        except Exception:  # noqa: BLE001
            log.exception("dns tcp query failed")
        finally:
            conn.close()

    # --- query handling ---------------------------------------------------------------

    def handle(self, data: bytes, tcp: bool = False) -> bytes | None:
        try:
            req = DNSRecord.parse(data)
            if not req.questions or req.header.qr != 0:
                return None
            q = req.q
            name = normalize(str(q.qname))
            qtype = q.qtype
        except (DNSError, IndexError, ValueError, struct.error):
            return None
        if name == PROBE_NAME:
            r = req.reply()
            if qtype == QTYPE.A:
                r.add_answer(RR(q.qname, QTYPE.A, rdata=A("127.0.0.1"), ttl=BLOCK_TTL))
            return r.pack()
        cfg = self._get_config()
        if cfg is None:
            return self._forward(data, req, tcp)
        if decide_domain(name, cfg.rules, cfg.blocked_categories) == Decision.block:
            self._report(name, "blocked_domain", lambda: category_of(name, cfg.rules))
            return self._blocked_reply(req, qtype)
        if qtype in (QTYPE.A, QTYPE.AAAA):
            self._report(name, "domain_query")
        if cfg.safe_search and qtype in (QTYPE.A, QTYPE.AAAA):
            target = safesearch_target(name)
            if target is not None:
                safe = self._safe_reply(req, qtype, target)
                if safe is not None:
                    return safe
        return self._forward(data, req, tcp)

    def _report(self, name: str, kind: str, category=None) -> None:
        """One event per second-level domain: ``blocked_domain`` (30 s) or ``domain_query`` (60 s)."""
        subject = second_level(name)
        if subject is None:
            return
        throttle = self._throttle if kind == "blocked_domain" else self._query_throttle
        now = time.monotonic()
        with self._throttle_lock:
            self._recent = [t for t in self._recent if now - t < 60.0]
            # The cap guards the noisy domain_query stream only; blocked_domain is the evidence
            # a parent most wants and has its own per-domain throttle.
            if kind == "domain_query" and len(self._recent) >= MAX_EVENTS_PER_MIN:
                return
            if not throttle.allow(subject, now):
                return
            if kind == "domain_query":
                self._recent.append(now)
        try:
            self._emit(kind, subject)
        except Exception:  # noqa: BLE001
            log.exception("domain event failed")
        if kind == "blocked_domain" and self._on_block is not None:
            try:  # same throttle as the event: the child sees one notice per site per 30 s
                self._on_block(subject, category() if category else None)
            except Exception:  # noqa: BLE001
                log.exception("blocked-site notice failed")

    @staticmethod
    def _blocked_reply(req: DNSRecord, qtype: int) -> bytes:
        r = req.reply()
        if qtype == QTYPE.A:
            r.add_answer(RR(req.q.qname, QTYPE.A, rdata=A("0.0.0.0"), ttl=BLOCK_TTL))
        elif qtype == QTYPE.AAAA:
            r.add_answer(RR(req.q.qname, QTYPE.AAAA, rdata=AAAA("::"), ttl=BLOCK_TTL))
        return r.pack()

    def _safe_reply(self, req: DNSRecord, qtype: int, target: str) -> bytes | None:
        addrs = self._lookup(target, qtype)
        if not addrs and (qtype == QTYPE.A or not self._lookup(target, QTYPE.A)):
            return None  # cannot resolve the safe name at all: fail open to the normal answer
        r = req.reply()
        r.add_answer(RR(req.q.qname, QTYPE.CNAME, rdata=CNAME(target), ttl=BLOCK_TTL))
        for rr in addrs:
            r.add_answer(RR(target, rr.rtype, rdata=rr.rdata, ttl=rr.ttl))
        return r.pack()

    def _lookup(self, target: str, qtype: int) -> list:
        key = (target, qtype)
        now = time.monotonic()
        with self._cache_lock:
            hit = self._cache.get(key)
        if hit is not None and hit[0] > now:
            return hit[1]
        raw = self._forward_raw(DNSRecord.question(target, QTYPE[qtype]).pack())
        out: list = []
        if raw is not None:
            try:
                parsed = DNSRecord.parse(raw)
                if normalize(str(parsed.q.qname)) != target:
                    raise DNSError("reply for another question")
                out = [rr for rr in parsed.rr if rr.rtype == qtype]
            except (DNSError, struct.error, IndexError, ValueError):
                out = []
        if out:
            ttl = min(min(rr.ttl for rr in out), SAFE_CACHE_MAX_SEC)
            with self._cache_lock:
                if len(self._cache) > 256:
                    self._cache.clear()
                self._cache[key] = (now + ttl, out)
        return out

    # --- upstream -------------------------------------------------------------------

    def _forward(self, data: bytes, req: DNSRecord, tcp: bool = False) -> bytes:
        raw = self._forward_raw(data, tcp)
        if raw is not None:
            return raw
        r = req.reply()
        r.header.rcode = RCODE.SERVFAIL
        return r.pack()

    def _ordered_upstreams(self) -> list[tuple[str, int]]:
        ups = list(self._upstreams())
        now = time.monotonic()
        live = [u for u in ups if self._cooldown.get(u, 0) <= now]
        return live or ups  # everything cooling down: try them all rather than none

    def _forward_raw(self, data: bytes, tcp: bool = False) -> bytes | None:
        for server in self._ordered_upstreams():
            host, port = server
            try:
                resp = self._ask(data, host, port, tcp)
            except OSError:
                resp = None
            if resp is not None:
                return resp
            self._cooldown[server] = time.monotonic() + UPSTREAM_COOLDOWN_SEC
        return None

    def _ask(self, data: bytes, host: str, port: int, tcp: bool) -> bytes | None:
        if tcp:  # a TCP client may get the full answer; a UDP client keeps the TC bit
            return self._forward_tcp(data, host, port)
        fam = socket.AF_INET6 if ":" in host else socket.AF_INET
        with socket.socket(fam, socket.SOCK_DGRAM) as s:
            s.settimeout(self._timeout)
            s.connect((host, port))  # only that server can answer this socket
            s.send(data)
            deadline = time.monotonic() + self._timeout
            while True:
                resp = s.recv(4096)
                if resp[:2] == data[:2]:  # transaction id must match
                    return resp
                if time.monotonic() > deadline:
                    return None

    def _forward_tcp(self, data: bytes, host: str, port: int) -> bytes | None:
        try:
            with socket.create_connection((host, port), timeout=self._timeout) as s:
                s.sendall(struct.pack("!H", len(data)) + data)
                (n,) = struct.unpack("!H", _recv_exact(s, 2))
                resp = _recv_exact(s, n)
                return resp if resp[:2] == data[:2] else None
        except (OSError, struct.error):
            return None


def _bind_pair(host: str, port: int) -> tuple[socket.socket, socket.socket]:
    fam = socket.AF_INET6 if ":" in host else socket.AF_INET
    udp = socket.socket(fam, socket.SOCK_DGRAM)
    try:
        udp.bind((host, port))
        tcp = socket.socket(fam, socket.SOCK_STREAM)
        try:
            tcp.bind((host, udp.getsockname()[1]))
            tcp.listen(16)
        except OSError:
            tcp.close()
            raise
    except OSError:
        udp.close()
        raise
    udp.settimeout(0.5)
    tcp.settimeout(0.5)
    return udp, tcp


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise OSError("connection closed")
        buf += chunk
    return buf
