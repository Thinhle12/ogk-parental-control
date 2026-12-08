# DNS filter (SP5) implementation plan

Spec: docs/superpowers/specs/2026-12-08-dns-filter-design.md (approved 2026-12-08). Native execution, TDD, one final review.

Tasks (each ends with a green suite and a commit):
1. core/dnscategories.py (data >= 200 entries, DoH list, SafeSearch map, default blocked categories) and core/dnsfilter.py (pure decision + safesearch_target); tests incl. 50/20 domain-set targets (tests/data/dns_*.txt).
2. service/dnsproxy.py: UDP+TCP DNS server on a configurable port (dnslib), block/SafeSearch/forward/probe name, fail-open upstream list, event throttle; tests on a temp port with a fake upstream.
3. service/dnsconfig.py: adapter DNS save/apply/restore through an injectable PowerShell runner, atomic saved-state file, DnsGuard check loop (probe -> restore on failure); tests with a fake runner; one read-only real listing smoke test.
4. service/dns.py DnsService (start proxy, retry on bind failure, guard loop, restore on stop/revoke) wired in service/main.py; cli: dns-restore, uninstall restores DNS.
5. Docs (agent README), CV20 KT-23.., full suites, final review, finish.
