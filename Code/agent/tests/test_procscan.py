import hashlib
import subprocess
import sys
import time
from types import SimpleNamespace

import psutil

from ogk_agent.service import procscan
from ogk_agent.service.procscan import HashCache, PsutilSource, kill_tree


def _write(tmp_path, data=b"hello", name="a.bin"):
    p = tmp_path / name
    p.write_bytes(data)
    return str(p)


def test_hash_cache_computes_sha256(tmp_path):
    path = _write(tmp_path)
    assert HashCache().compute(path) == hashlib.sha256(b"hello").hexdigest()


def test_hash_cache_reuses_cache_without_rereading(tmp_path, monkeypatch):
    path = _write(tmp_path)
    c = HashCache()
    first = c.compute(path)
    opened = []
    real_open = open
    monkeypatch.setattr("builtins.open", lambda *a, **k: opened.append(a) or real_open(*a, **k))
    assert c.compute(path) == first and c.get(path) == first
    assert opened == []


def test_hash_cache_rehashes_changed_file(tmp_path):
    path = _write(tmp_path)
    c = HashCache()
    old = c.compute(path)
    _write(tmp_path, b"hello world")
    assert c.get(path) is None
    assert c.compute(path) == hashlib.sha256(b"hello world").hexdigest() != old


def test_hash_cache_skips_large_file(tmp_path):
    path = _write(tmp_path, b"x" * 100)
    assert HashCache(max_bytes=10).compute(path) is None


def test_hash_cache_unreadable_returns_none(tmp_path):
    assert HashCache().compute(str(tmp_path / "missing.exe")) is None
    assert HashCache().get(str(tmp_path / "missing.exe")) is None


class FakeProc:
    def __init__(self, pid, name, exe, user, ctime=1.0, raises=False):
        self._raises = raises
        self.pid = pid
        self._info = {"pid": pid, "name": name, "exe": exe, "username": user, "create_time": ctime}

    @property
    def info(self):
        if self._raises:
            raise psutil.AccessDenied(self.pid)
        return self._info


def test_psutil_source_filters_by_username(tmp_path, monkeypatch):
    exe = _write(tmp_path, b"kid", "game.exe")
    procs = [
        FakeProc(1, "Game.exe", exe, "PC\Kid"),
        FakeProc(2, "game.exe", exe, "PC\admin"),
        FakeProc(3, "x.exe", exe, "PC\kid", raises=True),
    ]
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: procs)
    monkeypatch.setattr(procscan, "_process_sid", lambda pid: None)
    cache = HashCache()
    src = PsutilSource(set(), {"kid"}, cache)
    assert [p.pid for p in src.list()] == [1]
    assert src.list()[0].sha256 is None  # not hashed by listing
    cache.compute(exe)
    assert src.list()[0].sha256 == hashlib.sha256(b"kid").hexdigest()


def test_psutil_source_prefers_sid(tmp_path, monkeypatch):
    procs = [FakeProc(1, "a.exe", "", "PC\other"), FakeProc(2, "b.exe", "", "PC\kid")]
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: procs)
    monkeypatch.setattr(procscan, "_process_sid", lambda pid: {1: "S-1-5-21-9", 2: "S-1-5-21-8"}[pid])
    src = PsutilSource({"S-1-5-21-9"}, {"kid"}, HashCache())
    assert [p.pid for p in src.list()] == [1]


_PARENT = (
    "import subprocess,sys,time;"
    "c=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
    "print(c.pid,flush=True);time.sleep(60)"
)


def test_kill_tree_kills_child_and_parent():
    parent = subprocess.Popen([sys.executable, "-c", _PARENT], stdout=subprocess.PIPE, text=True)
    try:
        child_pid = int(parent.stdout.readline())
        ctime = psutil.Process(parent.pid).create_time()
        assert kill_tree(parent.pid, ctime) is True
        deadline = time.time() + 5
        while time.time() < deadline and (parent.poll() is None or psutil.pid_exists(child_pid)):
            time.sleep(0.05)
        assert parent.poll() is not None and not psutil.pid_exists(child_pid)
    finally:
        parent.kill()


def test_kill_tree_refuses_reused_pid():
    p = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"])
    try:
        assert kill_tree(p.pid, psutil.Process(p.pid).create_time() + 100) is False
        assert p.poll() is None
        assert kill_tree(999999, 1.0) is False
    finally:
        p.kill()
