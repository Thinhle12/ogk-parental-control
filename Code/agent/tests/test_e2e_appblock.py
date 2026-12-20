"""Real processes: a renamed copy of a system executable is found by its SHA-256 and killed,
an unrelated process survives. Real Store, HashCache, PsutilSource and kill_tree; only the helper
pipe is a fake. (The server leg of events/policies is covered by the SP1 tests.)"""
import getpass
import hashlib
import json
import shutil
import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import psutil
import pytest

from ogk_agent.service.appblock import AppBlocker
from ogk_agent.service.procscan import HashCache, PsutilSource, resolve_owner
from ogk_agent.store.repo import Device, Store, StoredPolicy

PING = Path(r"C:\Windows\System32\ping.exe")
pytestmark = pytest.mark.skipif(not PING.exists(), reason="needs ping.exe in System32")


class Link:
    hello_received_at = 1.0

    def __init__(self):
        self.sent = []

    def send(self, msg):
        self.sent.append(json.loads(msg))


def _policy(app_rules):
    return json.dumps({
        "daily_quota": {"weekday_minutes": 120, "weekend_minutes": 120},
        "weekly_schedule": [[True] * 48 for _ in range(7)],
        "app_rules": app_rules, "domain_rules": [], "safe_search_enforced": True,
        "offline_fallback": "fail_open", "offline_fallback_after_days": 3,
    })


def _spawn(exe):
    return subprocess.Popen([str(exe), "-n", "60", "127.0.0.1"], stdout=subprocess.DEVNULL)


def test_renamed_copy_killed_by_hash_and_unrelated_survives(tmp_path):
    game = tmp_path / "game.exe"
    shutil.copy(PING, game)
    other = tmp_path / "other.exe"
    shutil.copy(PING, other)
    # hash differs from `other` only if the files differ: make `other` a different binary
    with open(other, "ab") as f:
        f.write(b"\0")
    sha = hashlib.sha256(game.read_bytes()).hexdigest()

    store = Store(tmp_path / "agent.db")
    user = getpass.getuser()
    store.save_device(Device(
        server_url="https://s", ca_path=None, device_id=1, child_id=1, access_token="a",
        refresh_token="r", access_expires_at=datetime(2030, 1, 1, tzinfo=UTC),
        server_pubkey_b64="pk", enrolled_at=datetime(2026, 12, 1, tzinfo=UTC),
        state="enrolled", windows_user=user))
    store.save_policy(StoredPolicy(1, 1, _policy([
        {"process_name": "notepad.exe", "sha256": sha, "action": "block", "category": "game"}]), "sig"))

    sids, names = resolve_owner(user)
    cache = HashCache()
    link = Link()
    events = []
    blocker = AppBlocker(store, PsutilSource(sids, names, cache), cache, link, events.append,
                         lambda: datetime.now(UTC), time.monotonic)
    victim, bystander = _spawn(game), _spawn(other)
    stop = threading.Event()
    t = threading.Thread(target=blocker.run, args=(stop,), daemon=True)
    t.start()
    try:
        deadline = time.time() + 10
        while time.time() < deadline and victim.poll() is None:
            time.sleep(0.1)
        assert victim.poll() is not None, "renamed copy was not killed"
        assert bystander.poll() is None and psutil.pid_exists(bystander.pid)
        assert [e.subject for e in events] == ["game.exe"]
        assert link.sent == [{"v": 1, "type": "blocked", "app": "game.exe", "category": "game", "by_hash": True}]
    finally:
        stop.set()
        t.join(5)
        for p in (victim, bystander):
            p.kill()
        store.close()
