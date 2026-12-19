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


def _watch_pipe_name(name, stop):
    """Poll the pipe name; record any moment it can be squatted or is missing."""
    import pywintypes
    import win32file
    import win32pipe
    import winerror

    problems = []

    def run():
        while not stop.is_set():
            # A squatter's first-instance create must never succeed.
            try:
                h = win32pipe.CreateNamedPipe(
                    name,
                    win32pipe.PIPE_ACCESS_DUPLEX | 0x00080000,  # FILE_FLAG_FIRST_PIPE_INSTANCE
                    win32pipe.PIPE_TYPE_BYTE,
                    win32pipe.PIPE_UNLIMITED_INSTANCES,
                    512,
                    512,
                    0,
                    None,
                )
            except pywintypes.error:
                pass
            else:
                win32file.CloseHandle(h)
                problems.append("squatted")
            try:
                win32pipe.WaitNamedPipe(name, 1)
            except pywintypes.error as exc:
                if exc.winerror == winerror.ERROR_FILE_NOT_FOUND:
                    problems.append("missing")

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, problems


def _churn(name, n):
    for _ in range(n):
        c = PipeClient(name=name, verify_server=False)
        c.connect(timeout_sec=3)
        try:
            c.send(encode("hello", pid=1, session_id=1, helper_version="0.1"))
        except ConnectionError:
            pass
        c.close()


@win_only
@pytest.mark.parametrize("allowed", [None, Path("C:/nope.exe")], ids=["adopt", "reject"])
def test_pipe_name_never_vanishes(server_factory, name, allowed):
    server_factory(allowed)
    stop = threading.Event()
    t, problems = _watch_pipe_name(name, stop)
    try:
        _churn(name, 30)
        time.sleep(0.1)
    finally:
        stop.set()
        t.join(3)
    assert problems == []


@win_only
def test_oversize_warning_once_per_line(server_factory, client_factory, caplog):
    srv = server_factory(None)
    c = client_factory()
    c.send(b"x" * 20000 + b"\n")
    c.send(encode("report", idle_sec=5, fg_process=None))
    assert wait_for(lambda: srv.latest_report() is not None)
    hits = [r for r in caplog.records if "exceeds" in r.getMessage()]
    assert len(hits) == 1


@win_only
def test_create_failure_logs_squatting_rate_limited(name, caplog):
    import pywintypes
    import winerror

    srv = PipeServer(None, name=name)
    denied = pywintypes.error(winerror.ERROR_ACCESS_DENIED, "CreateNamedPipe", "Access is denied.")
    srv._log_create_failure(denied)
    srv._log_create_failure(denied)
    errors = [r for r in caplog.records if r.levelname == "ERROR"]
    assert len(errors) == 1
    assert "possible pipe squatting" in errors[0].getMessage()


@win_only
def test_accept_loop_survives_unexpected_error(server_factory, client_factory, monkeypatch, name):
    srv = server_factory(None)
    calls = []
    real = srv._client_allowed

    def flaky(handle):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        return real(handle)

    monkeypatch.setattr(srv, "_client_allowed", flaky)
    c1 = PipeClient(name=name, verify_server=False)
    c1.connect(timeout_sec=3)
    assert wait_for(lambda: calls)
    c1.close()
    c2 = client_factory()  # server still accepting after the error
    c2.send(encode("report", idle_sec=6, fg_process=None))
    assert wait_for(lambda: srv.latest_report() is not None, timeout=5)


def test_session_matches_pure():
    # M1
    from ogk_agent.ipc.pipe_server import session_matches

    assert session_matches(client_session=2, expected=None)
    assert session_matches(client_session=2, expected=2)
    assert not session_matches(client_session=1, expected=2)
    assert not session_matches(client_session=None, expected=2)


@win_only
def test_pipe_rejects_client_from_other_session(name):
    # M1: right exe, but the client runs outside the child's console session.
    srv = PipeServer(Path(psutil.Process().exe()), name=name, expected_session=lambda: 999_999)
    srv.start()
    c = PipeClient(name=name, verify_server=False)
    try:
        c.connect(timeout_sec=3)
        try:
            c.send(encode("hello", pid=os.getpid(), session_id=1, helper_version="0.1"))
            c.send(encode("report", idle_sec=1, fg_process="x.exe"))
        except ConnectionError:
            pass
        done = threading.Event()

        def drain():
            for _ in c.messages():
                pass
            done.set()

        threading.Thread(target=drain, daemon=True).start()
        assert done.wait(3), "server should drop a client from another session"
        assert srv.latest_report() is None
        assert srv.hello_received_at is None
    finally:
        c.close()
        srv.stop()


@win_only
def test_pipe_accepts_client_in_expected_session(client_factory, name):
    import win32ts

    mine = win32ts.ProcessIdToSessionId(os.getpid())
    srv = PipeServer(Path(psutil.Process().exe()), name=name, expected_session=lambda: mine)
    srv.start()
    try:
        c = client_factory()
        c.send(encode("report", idle_sec=9, fg_process=None))
        assert wait_for(lambda: srv.latest_report() is not None)
    finally:
        srv.stop()


@win_only
def test_view_today_calls_hook_and_is_not_a_report(name):
    calls = []
    srv = PipeServer(None, name=name, on_view_today=lambda: calls.append(1))
    srv.start()
    try:
        c = PipeClient(name=name, verify_server=False)
        c.connect(timeout_sec=3)
        c.send(encode("view_today"))
        assert wait_for(lambda: calls == [1])
        assert srv.latest_report() is None
        c.close()
    finally:
        srv.stop()


@win_only
def test_child_request_calls_hook_with_validated_fields(name):
    calls = []
    srv = PipeServer(None, name=name, on_child_request=lambda *a: calls.append(a))
    srv.start()
    try:
        c = PipeClient(name=name, verify_server=False)
        c.connect(timeout_sec=3)
        c.send(b'{"v":1,"type":"child_request","kind":"bogus","message":"x"}\n')  # ignored, connection survives
        c.send(encode("child_request", kind="extend_time", minutes=20, message="bài tập"))
        assert wait_for(lambda: calls == [("extend_time", 20, "bài tập")])
        assert srv.latest_report() is None
        c.close()
    finally:
        srv.stop()
