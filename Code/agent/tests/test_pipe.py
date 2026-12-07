import os
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest

win_only = pytest.mark.skipif(sys.platform != "win32", reason="named pipes are Windows-only")

if sys.platform == "win32":
    import psutil

    from ogk_agent.ipc.pipe_client import PipeClient
    from ogk_agent.ipc.pipe_server import PipeServer
    from ogk_agent.ipc.protocol import encode


def wait_for(pred, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.02)
    return pred()


def pipe_name() -> str:
    return f"\\\\.\\pipe\\ogk-test-{uuid.uuid4().hex}"


@pytest.fixture
def name():
    return pipe_name()


@pytest.fixture
def server_factory(name):
    servers = []

    def make(allowed=None):
        srv = PipeServer(allowed, name=name)
        srv.start()
        servers.append(srv)
        return srv

    yield make
    for srv in servers:
        srv.stop()


@pytest.fixture
def client_factory(name):
    clients = []

    def make():
        c = PipeClient(name=name, verify_server=False)
        c.connect(timeout_sec=3)
        clients.append(c)
        return c

    yield make
    for c in clients:
        c.close()


def collect(client, out):
    def run():
        for msg in client.messages():
            out.append(msg)

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


@win_only
def test_pipe_hello_report_roundtrip(server_factory, client_factory):
    srv = server_factory(None)
    assert srv.latest_report() is None
    assert srv.hello_received_at is None
    c = client_factory()
    before = time.monotonic()
    c.send(encode("hello", pid=1, session_id=1, helper_version="0.1"))
    c.send(encode("report", idle_sec=42, fg_process="game.exe"))
    assert wait_for(lambda: srv.latest_report() is not None)
    idle, fg, at = srv.latest_report()
    assert (idle, fg) == (42, "game.exe")
    assert before <= at <= time.monotonic()
    assert srv.hello_received_at is not None
    assert srv.lock_ack_at is None
    c.send(encode("ack", what="warn_shown"))
    c.send(encode("ack", what="lock_shown"))
    assert wait_for(lambda: srv.lock_ack_at is not None)


@win_only
def test_server_to_client_messages(server_factory, client_factory):
    srv = server_factory(None)
    c = client_factory()
    got = []
    t = collect(c, got)
    c.send(encode("hello", pid=1, session_id=1, helper_version="0.1"))
    assert wait_for(lambda: srv.hello_received_at is not None)
    srv.send(encode("state", mode="allowed", remaining_sec=100))
    srv.send(encode("warn", minutes=5))
    assert wait_for(lambda: len(got) == 2)
    assert got[0]["type"] == "state" and got[0]["remaining_sec"] == 100
    assert got[1] == {"v": 1, "type": "warn", "minutes": 5}
    srv.stop()
    t.join(timeout=3)
    assert not t.is_alive()


@win_only
def test_invalid_lines_ignored_client_kept(server_factory, client_factory):
    srv = server_factory(None)
    c = client_factory()
    c.send(b"garbage\n")
    c.send(b'{"v": 2, "type": "report", "idle_sec": 1}\n')
    c.send(encode("report", idle_sec=10**8))  # out of bounds
    c.send(b"x" * 5000 + b"\n")  # oversize line
    c.send(encode("report", idle_sec=7, fg_process=None))
    assert wait_for(lambda: srv.latest_report() is not None)
    assert srv.latest_report()[:2] == (7, None)


@win_only
def test_split_writes_are_reassembled(server_factory, client_factory):
    srv = server_factory(None)
    c = client_factory()
    raw = encode("report", idle_sec=3, fg_process="a.exe")
    c.send(raw[:5])
    time.sleep(0.05)
    c.send(raw[5:] + encode("ack", what="lock_shown"))
    assert wait_for(lambda: srv.lock_ack_at is not None)
    assert srv.latest_report()[:2] == (3, "a.exe")


@win_only
def test_pipe_rejects_wrong_exe(server_factory, name):
    srv = server_factory(Path("C:/nope.exe"))
    c = PipeClient(name=name, verify_server=False)
    c.connect(timeout_sec=3)
    try:
        try:
            c.send(encode("hello", pid=1, session_id=1, helper_version="0.1"))
            c.send(encode("report", idle_sec=1, fg_process="x.exe"))
        except ConnectionError:
            pass
        done = threading.Event()

        def drain():
            for _ in c.messages():
                pass
            done.set()

        threading.Thread(target=drain, daemon=True).start()
        assert done.wait(3), "server should drop a client with the wrong exe"
        assert srv.latest_report() is None
        assert srv.hello_received_at is None
    finally:
        c.close()


@win_only
def test_pipe_accepts_matching_exe(server_factory, client_factory):
    own_exe = Path(psutil.Process().exe())
    srv = server_factory(Path(str(own_exe).upper()))
    c = client_factory()
    c.send(encode("report", idle_sec=9, fg_process=None))
    assert wait_for(lambda: srv.latest_report() is not None)


@win_only
def test_new_client_replaces_old(server_factory, client_factory):
    srv = server_factory(None)
    c1 = client_factory()
    c1.send(encode("report", idle_sec=1, fg_process=None))
    assert wait_for(lambda: srv.latest_report() is not None)
    old_done = threading.Event()

    def drain():
        for _ in c1.messages():
            pass
        old_done.set()

    threading.Thread(target=drain, daemon=True).start()
    c2 = client_factory()
    assert old_done.wait(3), "previous client should be dropped"
    c2.send(encode("report", idle_sec=2, fg_process=None))
    assert wait_for(lambda: srv.latest_report()[0] == 2)
    got = []
    collect(c2, got)
    srv.send(encode("toast", text="hi"))
    assert wait_for(lambda: got == [{"v": 1, "type": "toast", "text": "hi"}])


@win_only
def test_report_kept_after_disconnect_and_send_without_client(server_factory, name):
    srv = server_factory(None)
    srv.send(encode("toast", text="nobody"))  # no client: silently dropped
    c = PipeClient(name=name, verify_server=False)
    c.connect(timeout_sec=3)
    c.send(encode("report", idle_sec=4, fg_process=None))
    assert wait_for(lambda: srv.latest_report() is not None)
    c.close()
    time.sleep(0.1)
    srv.send(encode("toast", text="gone"))  # write fails or no client: no raise
    assert srv.latest_report()[:2] == (4, None)


@win_only
def test_stop_is_fast_and_threads_end(name):
    srv = PipeServer(None, name=name)
    srv.start()
    c = PipeClient(name=name, verify_server=False)
    c.connect(timeout_sec=3)
    c.send(encode("report", idle_sec=1, fg_process=None))
    assert wait_for(lambda: srv.latest_report() is not None)
    t0 = time.monotonic()
    srv.stop()
    assert time.monotonic() - t0 < 2.0
    c.close()
    assert wait_for(
        lambda: not any(t.name.startswith("ogk-pipe") for t in threading.enumerate())
    )


@win_only
def test_client_connect_timeout(name):
    c = PipeClient(name=name, verify_server=False)
    t0 = time.monotonic()
    with pytest.raises(TimeoutError):
        c.connect(timeout_sec=0.3)
    assert time.monotonic() - t0 < 2.0


@win_only
def test_pipe_dacl(server_factory, name):
    import ntsecuritycon
    import win32file
    import win32security

    server_factory(None)
    h = win32file.CreateFile(
        # READ_CONTROL via ownership: the test user created (owns) the pipe.
        name, ntsecuritycon.READ_CONTROL, 0, None, win32file.OPEN_EXISTING, 0, None
    )
    try:
        sd = win32security.GetSecurityInfo(
            h, win32security.SE_KERNEL_OBJECT, win32security.DACL_SECURITY_INFORMATION
        )
    finally:
        win32file.CloseHandle(h)
    dacl = sd.GetSecurityDescriptorDacl()
    aces = {}
    for i in range(dacl.GetAceCount()):
        (ace_type, _flags), mask, sid = dacl.GetAce(i)
        assert ace_type == win32security.ACCESS_ALLOWED_ACE_TYPE
        aces[win32security.ConvertSidToStringSid(sid)] = mask
    from ogk_agent.ipc.pipe_server import _current_user_sid

    assert set(aces) == {"S-1-5-18", "S-1-5-32-544", "S-1-5-4", _current_user_sid()}
    full = ntsecuritycon.FILE_ALL_ACCESS
    assert aces["S-1-5-18"] & full == full
    assert aces["S-1-5-32-544"] & full == full
    assert aces["S-1-5-4"] == (
        ntsecuritycon.FILE_READ_DATA
        | ntsecuritycon.FILE_WRITE_DATA
        | ntsecuritycon.FILE_READ_ATTRIBUTES
        | ntsecuritycon.SYNCHRONIZE
    )
    # No instance creation (squatting), no DACL/owner changes for the child.
    assert aces["S-1-5-4"] & ntsecuritycon.FILE_CREATE_PIPE_INSTANCE == 0
    assert aces["S-1-5-4"] & (ntsecuritycon.WRITE_DAC | ntsecuritycon.WRITE_OWNER) == 0


@win_only
def test_wrong_exe_logs_warning(server_factory, name, caplog):
    server_factory(Path("C:/nope.exe"))
    c = PipeClient(name=name, verify_server=False)
    c.connect(timeout_sec=3)
    try:
        assert wait_for(lambda: any("rejected" in r.getMessage() for r in caplog.records))
        rec = next(r for r in caplog.records if "rejected" in r.getMessage())
        assert rec.levelname == "WARNING"
        assert f"pid={os.getpid()}" in rec.getMessage()
    finally:
        c.close()


def test_server_session_check():
    from ogk_agent.ipc.pipe_client import server_session_ok

    assert server_session_ok(0, verify=True)
    assert not server_session_ok(1, verify=True)
    assert not server_session_ok(None, verify=True)  # unknown session
    assert server_session_ok(1, verify=False)
    assert server_session_ok(None, verify=False)


@win_only
def test_client_refuses_server_outside_session_0(server_factory, name):
    import win32ts

    if win32ts.ProcessIdToSessionId(os.getpid()) == 0:
        pytest.skip("test process runs in session 0")
    server_factory(None)
    c = PipeClient(name=name)  # verify_server defaults to True
    with pytest.raises(ConnectionRefusedError):
        c.connect(timeout_sec=3)
    with pytest.raises(ConnectionError):
        c.send(encode("hello", pid=1, session_id=1, helper_version="0.1"))
    c.close()
