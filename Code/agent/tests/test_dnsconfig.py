import json

import pytest

from ogk_agent.service import dnsconfig
from ogk_agent.service.dnsconfig import DnsGuard, adapters_from_json, save_state, load_state


def ad(idx, alias="Ethernet", fam=4, servers=("192.168.1.1",), static=False, guid="{G%d}"):
    return {"index": idx, "alias": alias, "guid": guid % idx if "%" in guid else guid, "family": fam,
            "servers": list(servers), "static": static}


class FakeNet:
    """Stands in for the PowerShell layer: a list of adapter rows plus a call log."""

    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    def list(self):
        return json.loads(json.dumps(self.rows))

    def set(self, index, family, servers):
        self.calls.append(("set", index, family, tuple(servers)))
        for r in self.rows:
            if r["index"] == index and r["family"] == family:
                r["servers"], r["static"] = list(servers), True

    def reset(self, index, family):
        self.calls.append(("reset", index, family))
        for r in self.rows:
            if r["index"] == index and r["family"] == family:
                r["servers"], r["static"] = ["192.168.1.1"], False

    def run_ops(self, ops):
        self.batches = getattr(self, "batches", 0) + 1
        if getattr(self, "fail_ops", False):
            raise RuntimeError("powershell failed")
        for op in ops:
            (self.set if op[0] == "set" else self.reset)(*op[1:])


@pytest.fixture
def guard(tmp_path):
    net = FakeNet([ad(1), ad(1, fam=6, servers=("fe80::1",))])
    return DnsGuard(net, tmp_path / "dns_saved.json", probe=lambda: True), net


def test_apply_saves_state_and_points_to_loopback(guard):
    g, net = guard
    g.apply()
    assert {(r["family"], tuple(r["servers"])) for r in net.rows} == {(4, ("127.0.0.1",)), (6, ("::1",))}
    saved = load_state(g.state_path)
    assert saved[0]["servers"] == ["192.168.1.1"] and saved[0]["static"] is False


def test_apply_twice_never_overwrites_saved_with_loopback(guard):
    g, net = guard
    g.apply()
    g.apply()
    assert load_state(g.state_path)[0]["servers"] == ["192.168.1.1"]
    assert sum(c[0] == "set" for c in net.calls) == 2  # second apply changes nothing


def test_restore_resets_automatic_and_sets_static(tmp_path):
    net = FakeNet([ad(1), ad(2, "Wi-Fi", servers=("9.9.9.9",), static=True)])
    g = DnsGuard(net, tmp_path / "s.json", probe=lambda: True)
    g.apply()
    g.restore()
    by = {r["index"]: r for r in net.rows}
    assert by[1]["servers"] == ["192.168.1.1"] and by[1]["static"] is False
    assert by[2]["servers"] == ["9.9.9.9"] and by[2]["static"] is True
    assert not g.state_path.exists()


def test_check_reapplies_when_child_changes_dns(guard):
    g, net = guard
    g.apply()
    net.set(1, 4, ["8.8.8.8"])
    g.check()
    assert next(r for r in net.rows if r["family"] == 4)["servers"] == ["127.0.0.1"]


def test_new_adapter_is_covered(guard):
    g, net = guard
    g.apply()
    net.rows.append(ad(5, "USB", servers=("10.0.0.1",)))
    g.check()
    assert next(r for r in net.rows if r["index"] == 5)["servers"] == ["127.0.0.1"]
    g.restore()
    assert next(r for r in net.rows if r["index"] == 5)["servers"] == ["192.168.1.1"]


def test_failed_probe_restores_dns_once_then_reapplies_when_healthy(tmp_path):
    healthy = {"v": True}
    net = FakeNet([ad(1)])
    g = DnsGuard(net, tmp_path / "s.json", probe=lambda: healthy["v"])
    g.check()
    assert net.rows[0]["servers"] == ["127.0.0.1"]
    healthy["v"] = False
    g.check()
    g.check()
    assert net.rows[0]["servers"] == ["192.168.1.1"] and g.degraded
    n = len(net.calls)
    g.check()
    assert len(net.calls) == n  # no repeated work while degraded
    healthy["v"] = True
    g.check()
    assert net.rows[0]["servers"] == ["127.0.0.1"] and not g.degraded


def test_loopback_without_saved_state_restores_to_automatic(tmp_path):
    net = FakeNet([ad(1, servers=("127.0.0.1",), static=True)])
    g = DnsGuard(net, tmp_path / "missing.json", probe=lambda: True)
    g.restore()
    assert ("reset", 1, 4) in net.calls


def test_skips_loopback_and_tunnel_adapters(tmp_path):
    net = FakeNet([ad(1), ad(9, "Loopback Pseudo-Interface 1", servers=("::1",)), ad(8, "isatap.lan", servers=())])
    g = DnsGuard(net, tmp_path / "s.json", probe=lambda: True)
    g.apply()
    assert {r["index"] for r in net.rows if r["servers"] == ["127.0.0.1"]} == {1}


def test_restore_without_any_state_is_a_noop(tmp_path):
    net = FakeNet([ad(1)])
    DnsGuard(net, tmp_path / "none.json", probe=lambda: True).restore()
    assert net.calls == []


def test_corrupt_state_file_is_ignored(tmp_path):
    p = tmp_path / "s.json"
    p.write_text("{not json")
    assert load_state(p) == []


def test_upstream_servers_exclude_loopback_and_have_fallbacks(tmp_path):
    g = DnsGuard(FakeNet([ad(1)]), tmp_path / "s.json", probe=lambda: True)
    g.apply()
    ups = g.upstream_servers()
    assert ups[0] == ("192.168.1.1", 53) and ("1.1.1.1", 53) in ups and ("127.0.0.1", 53) not in ups


def test_adapters_from_json_handles_single_object_and_junk():
    one = '{"index":1,"alias":"E","guid":"{g}","family":4,"servers":"1.1.1.1","static":false}'
    assert adapters_from_json(one)[0]["servers"] == ["1.1.1.1"]
    assert adapters_from_json("") == [] and adapters_from_json("[]") == []


def test_real_powershell_listing_smoke():
    rows = dnsconfig.PowerShellNet().list()  # read-only: never changes anything
    assert isinstance(rows, list)
    for r in rows:
        assert {"index", "alias", "family", "servers", "static"} <= set(r)


def test_restore_is_one_batched_call_for_many_adapters(tmp_path):
    net = FakeNet([ad(i, f"A{i}") for i in range(1, 6)] + [ad(i, f"A{i}", fam=6, servers=("fe80::1",)) for i in range(1, 6)])
    g = DnsGuard(net, tmp_path / "s.json", probe=lambda: True)
    g.apply()
    assert net.batches == 1
    g.restore()
    assert net.batches == 2  # one process for all ten adapters
    assert all(r["servers"] != ["127.0.0.1"] and r["servers"] != ["::1"] for r in net.rows)


def test_failed_restore_keeps_state_for_retry(tmp_path):
    net = FakeNet([ad(1)])
    g = DnsGuard(net, tmp_path / "s.json", probe=lambda: True)
    g.apply()
    net.fail_ops = True
    with pytest.raises(RuntimeError):
        g.restore()
    assert g.state_path.exists()


def test_never_records_loopback_as_original(tmp_path):
    net = FakeNet([ad(1, servers=("127.0.0.1", "8.8.8.8"), static=True)])
    g = DnsGuard(net, tmp_path / "s.json", probe=lambda: True)
    g.apply()
    assert load_state(g.state_path)[0]["servers"] == ["8.8.8.8"]
    g.restore()
    assert net.rows[0]["servers"] == ["8.8.8.8"] and net.rows[0]["static"] is True


def test_state_backup_survives_deleted_main_file(tmp_path):
    net = FakeNet([ad(1, servers=("9.9.9.9",), static=True)])
    g = DnsGuard(net, tmp_path / "s.json", probe=lambda: True)
    g.apply()
    g.state_path.unlink()  # child (or antivirus) deletes the state file
    g.restore()
    assert net.rows[0]["servers"] == ["9.9.9.9"] and net.rows[0]["static"] is True


def test_ipv6_untouched_when_proxy_has_no_ipv6_listener(tmp_path):
    net = FakeNet([ad(1), ad(1, fam=6, servers=("fe80::1",))])
    g = DnsGuard(net, tmp_path / "s.json", probe=lambda: True)
    g.use_v6 = False
    g.apply()
    assert {r["family"]: r["servers"] for r in net.rows} == {4: ["127.0.0.1"], 6: ["fe80::1"]}
