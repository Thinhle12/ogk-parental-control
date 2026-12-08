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
from ogk_agent.core.dnsfilter import Decision, decide_domain, normalize, safesearch_target

log = logging.getLogger(__name__)

PROBE_NAME = "ogk-probe.ogk.invalid"
BLOCK_TTL = 60
SAFE_CACHE_MAX_SEC = 300
MAX_UDP_QUERY = 512
MAX_TCP_QUERY = 4096


@dataclass
class DnsConfig:
    rules: list[DomainRule]
    safe_search: bool


Upstreams = Callable[[], list[tuple[str, int]]]


class DnsProxy:
    def __init__(self, get_config: Callable[[], DnsConfig | None], upstreams: Upstreams,
                 emit: Callable[[str], None], port: int = 53, timeout: float = 2.0) -> None:
        self._get_config = get_config
        self._upstreams = upstreams
        self._emit = emit
        self._want_port = port
        self.port = port
        self._timeout = timeout
        self._throttle = Throttle(30.0)
        self._throttle_lock = threading.Lock()
        self._cache: dict[tuple[str, int], tuple[float, list]] = {}
        self._cache_lock = threading.Lock()
        self._stop = threading.Event()
        self._udp: socket.socket | None = None
        self._tcp: socket.socket | None = None
        self._pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="ogk-dns")
        self._threads: list[threading.Thread] = []

    # --- lifecycle ------------------------------------------------------------------

    def start(self) -> None:
        udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            udp.bind(("127.0.0.1", self._want_port))
            self.port = udp.getsockname()[1]
            tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                tcp.bind(("127.0.0.1", self.port))
                tcp.listen(16)
            except OSError:
                tcp.close()
                raise
        except OSError:
            udp.close()
            raise
        udp.settimeout(0.5)
        tcp.settimeout(0.5)
        self._udp, self._tcp = udp, tcp
        for target in (self._udp_loop, self._tcp_loop):
            t = threading.Thread(target=target, name=f"ogk-{target.__name__}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        for s in (self._udp, self._tcp):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass
        for t in self._threads:
            t.join(2)
        self._pool.shutdown(wait=False, cancel_futures=True)

    # --- transports -----------------------------------------------------------------

    def _udp_loop(self) -> None:
        while not self._stop.is_set():
            try:
                data, addr = self._udp.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                return
            if len(data) <= MAX_UDP_QUERY:
                try:
                    self._pool.submit(self._serve_udp, data, addr)
                except RuntimeError:
                    return

    def _serve_udp(self, data: bytes, addr) -> None:
        try:
            reply = self.handle(data)
            if reply is not None:
                self._udp.sendto(reply, addr)
        except Exception:  # noqa: BLE001 - one bad packet must not end the service
            log.exception("dns udp query failed")

    def _tcp_loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._tcp.accept()
            except socket.timeout:
                continue
            except OSError:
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
            reply = self.handle(_recv_exact(conn, n))
            if reply is not None:
                conn.sendall(struct.pack("!H", len(reply)) + reply)
        except (OSError, struct.error):
            pass
        except Exception:  # noqa: BLE001
            log.exception("dns tcp query failed")
        finally:
            conn.close()

    # --- query handling ---------------------------------------------------------------

    def handle(self, data: bytes) -> bytes | None:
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
            return self._forward(data, req)
        if decide_domain(name, cfg.rules) == Decision.block:
            self._report(name)
            return self._blocked_reply(req, qtype)
        if cfg.safe_search and qtype in (QTYPE.A, QTYPE.AAAA):
            target = safesearch_target(name)
            if target is not None:
                safe = self._safe_reply(req, qtype, target)
                if safe is not None:
                    return safe
        return self._forward(data, req)

    def _report(self, name: str) -> None:
        with self._throttle_lock:
            ok = self._throttle.allow(name, time.monotonic())
        if ok:
            try:
                self._emit(name)
            except Exception:  # noqa: BLE001
                log.exception("blocked_domain event failed")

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
        if not addrs:
            return None  # cannot resolve the safe name: fail open to the normal answer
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
                out = [rr for rr in DNSRecord.parse(raw).rr if rr.rtype == qtype]
            except (DNSError, struct.error):
                out = []
        if out:
            ttl = min(min(rr.ttl for rr in out), SAFE_CACHE_MAX_SEC)
            with self._cache_lock:
                if len(self._cache) > 256:
                    self._cache.clear()
                self._cache[key] = (now + ttl, out)
        return out

    # --- upstream -------------------------------------------------------------------

    def _forward(self, data: bytes, req: DNSRecord) -> bytes:
        raw = self._forward_raw(data)
        if raw is not None:
            return raw
        r = req.reply()
        r.header.rcode = RCODE.SERVFAIL
        return r.pack()

    def _forward_raw(self, data: bytes) -> bytes | None:
        for host, port in self._upstreams():
            try:
                with socket.socket(socket.AF_INET6 if ":" in host else socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.settimeout(self._timeout)
                    s.sendto(data, (host, port))
                    resp, _ = s.recvfrom(4096)
                if len(resp) >= 3 and resp[2] & 0x02:  # TC bit: retry the same server over TCP
                    resp = self._forward_tcp(data, host, port) or resp
                return resp
            except OSError:
                continue
        return None

    def _forward_tcp(self, data: bytes, host: str, port: int) -> bytes | None:
        try:
            with socket.create_connection((host, port), timeout=self._timeout) as s:
                s.sendall(struct.pack("!H", len(data)) + data)
                (n,) = struct.unpack("!H", _recv_exact(s, 2))
                return _recv_exact(s, n)
        except (OSError, struct.error):
            return None


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = b""
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise OSError("connection closed")
        buf += chunk
    return buf
