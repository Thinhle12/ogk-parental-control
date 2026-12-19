import contextlib
import hashlib
import logging
from datetime import datetime, timezone
import signal
import threading

import pytest

from ogk_agent import cli, paths
from ogk_agent.core.enforcer import Decision
from ogk_agent.net.pinning import der_to_pem
from ogk_agent.service import engine as engine_mod
from ogk_agent.service import main as service_main
from ogk_agent.service.engine import SessionInfo
from ogk_agent.store.repo import Device, Store


_REAL_LOCAL_GROUPS = cli.local_groups
_REAL_START_REALTIME = service_main.start_realtime

_FAKE_DER = b"\x30\x03\x02\x01\x07"  # served by the stubbed fetch_server_cert
_FAKE_SHA = hashlib.sha256(_FAKE_DER).hexdigest()


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "ogkdata"
    monkeypatch.setenv("OGK_DATA_DIR", str(d))
    monkeypatch.setattr(cli, "local_groups", lambda user: ["Users"])
    monkeypatch.setattr(cli, "is_user_admin", lambda: True)  # enroll/install run elevated
    # Real DACLs would lock the test user out of its own tmp dir; covered by the acl tests.
    monkeypatch.setattr(cli, "secure_dirs", lambda: paths.DB_DIR.mkdir(parents=True, exist_ok=True))
    # No real TLS server behind https://testserver: the pinned fetch returns a fixed DER.
    monkeypatch.setattr(cli, "fetch_server_cert", lambda host, port: _FAKE_DER)
    return d


@pytest.fixture(autouse=True)
def realtime_starts(monkeypatch):
    """No real WebSocket from run-console tests (covered by test_realtime); records the calls."""
    calls = []
    monkeypatch.setattr(service_main, "start_realtime", lambda *a, **kw: calls.append((a, kw)))
    return calls


def _enroll_argv(code, *extra):
    return ["enroll", "--server", "https://testserver", "--code", code, "--windows-user", "kid",
            "--cert-sha256", _FAKE_SHA, *extra]


def _saved_device():
    """The enrolled device, or None; closes its connection (no DB is created)."""
    if not paths.DB_PATH.exists():
        return None
    with contextlib.closing(Store(paths.DB_PATH)) as st:
        return st.get_device()


def _factory(server):
    return lambda url, ca: server


def test_paths_follow_env_at_call_time(tmp_path, monkeypatch):
    monkeypatch.setenv("OGK_DATA_DIR", str(tmp_path / "x"))
    assert paths.DATA_DIR == tmp_path / "x"
    assert paths.DB_DIR == tmp_path / "x" / "db"
    assert paths.DB_PATH == tmp_path / "x" / "db" / "agent.db"
    assert paths.LOG_DIR == tmp_path / "x" / "logs"
    assert paths.HELPER_EXE.name == "ogk-helper.exe"


def test_enroll_saves_device_and_pubkey(server, pairing_code, data_dir, capsys):
    rc = cli.main(_enroll_argv(pairing_code, "--server-pubkey", server.server_pubkey),
                  http_factory=_factory(server))
    assert rc == 0
    dev = _saved_device()
    assert dev.state == "enrolled"
    assert dev.server_pubkey_b64 == server.server_pubkey
    assert dev.windows_user == "kid"
    assert dev.server_url == "https://testserver"
    out = capsys.readouterr().out
    assert str(dev.device_id) in out and str(dev.child_id) in out
    assert dev.access_token not in out and dev.refresh_token not in out


def test_enroll_closes_its_database_connection(server, pairing_code, data_dir, monkeypatch):
    closed = []

    class RecordingStore(cli.Store):
        def close(self):
            closed.append(True)
            super().close()

    monkeypatch.setattr(cli, "Store", RecordingStore)
    assert cli.main(_enroll_argv(pairing_code), http_factory=_factory(server)) == 0
    assert closed  # not left to the garbage collector (ResourceWarning: unclosed database)


def test_enroll_rejects_pubkey_mismatch(server, pairing_code, data_dir):
    rc = cli.main(_enroll_argv(pairing_code, "--server-pubkey", "AAAA"),
                  http_factory=_factory(server))
    assert rc == 3
    assert _saved_device() is None


# ---- certificate pinning (https) ----------------------------------------


def _https_argv(code, *extra):
    return ["enroll", "--server", "https://testserver", "--code", code, "--windows-user", "kid",
            *extra]


@pytest.fixture
def fetched(monkeypatch):
    seen = []

    def fake_fetch(host, port):
        seen.append((host, port))
        return _FAKE_DER

    monkeypatch.setattr(cli, "fetch_server_cert", fake_fetch)
    return seen


def _recording_factory(server, calls):
    def factory(url, ca):
        calls.append((url, ca))
        return server
    return factory


def _pem_path():
    return paths.DATA_DIR / "pinned_server.pem"


def test_enroll_https_requires_cert_sha256(server, pairing_code, fetched, capsys):
    calls = []
    rc = cli.main(_https_argv(pairing_code), http_factory=_recording_factory(server, calls))
    assert rc == 2 and calls == [] and fetched == []
    assert "--cert-sha256" in capsys.readouterr().err
    assert not paths.DB_PATH.exists()


def test_enroll_bad_cert_sha256_format_exit_2(server, pairing_code, fetched):
    calls = []
    rc = cli.main(_https_argv(pairing_code, "--cert-sha256", "abc"),
                  http_factory=_recording_factory(server, calls))
    assert rc == 2 and calls == [] and fetched == []


def test_enroll_wrong_fingerprint_exit_3_saves_nothing(server, pairing_code, fetched, capsys):
    calls = []
    rc = cli.main(_https_argv(pairing_code, "--cert-sha256", hashlib.sha256(b"other").hexdigest()),
                  http_factory=_recording_factory(server, calls))
    assert rc == 3
    assert fetched == [("testserver", 443)]
    assert calls == []  # nothing (no pairing code) was sent over the unverified channel
    assert not _pem_path().exists()
    assert _saved_device() is None
    err = capsys.readouterr().err
    assert "does not match" in err and pairing_code not in err


def test_enroll_right_fingerprint_saves_pem_and_ca_path(server, pairing_code, fetched):
    calls = []
    colon = ":".join(_FAKE_SHA[i:i + 2] for i in range(0, 64, 2)).upper()
    rc = cli.main(_https_argv(pairing_code, "--cert-sha256", colon),
                  http_factory=_recording_factory(server, calls))
    assert rc == 0
    pem = _pem_path()
    assert pem.read_text() == der_to_pem(_FAKE_DER)
    assert calls == [("https://testserver", str(pem))]
    dev = _saved_device()
    assert dev.ca_path == str(pem) and dev.server_url == "https://testserver"
    assert not list(paths.DATA_DIR.glob("*.tmp"))


def test_enroll_custom_port_is_used_for_fetch(server, pairing_code, fetched):
    argv = ["enroll", "--server", "https://testserver:8443", "--code", pairing_code,
            "--windows-user", "kid", "--cert-sha256", _FAKE_SHA]
    assert cli.main(argv, http_factory=_factory(server)) == 0
    assert fetched == [("testserver", 8443)]


def test_enroll_pinned_claim_rejected_leaves_no_pem(server, fetched):
    rc = cli.main(_https_argv("BADCODE1", "--cert-sha256", _FAKE_SHA), http_factory=_factory(server))
    assert rc == 3
    assert not _pem_path().exists()
    assert not list(paths.DATA_DIR.glob("*.tmp"))
    assert _saved_device() is None


def test_enroll_pinned_claim_rejected_keeps_previous_pem(server, fetched, data_dir):
    data_dir.mkdir(parents=True, exist_ok=True)
    _pem_path().write_text("previous")
    rc = cli.main(_https_argv("BADCODE1", "--cert-sha256", _FAKE_SHA), http_factory=_factory(server))
    assert rc == 3
    assert _pem_path().read_text() == "previous"


def test_enroll_fetch_failure_exit_3(server, pairing_code, monkeypatch):
    def boom(host, port):
        raise OSError("connection refused")

    monkeypatch.setattr(cli, "fetch_server_cert", boom)
    rc = cli.main(_https_argv(pairing_code, "--cert-sha256", _FAKE_SHA), http_factory=_factory(server))
    assert rc == 3
    assert not _pem_path().exists()


def test_enroll_http_without_dev_exit_2(server, pairing_code, capsys):
    calls = []
    argv = ["enroll", "--server", "http://testserver", "--code", pairing_code, "--windows-user", "kid"]
    assert cli.main(argv, http_factory=_recording_factory(server, calls)) == 2
    assert calls == []
    assert "--dev" in capsys.readouterr().err


def test_enroll_http_with_dev_ok(server, pairing_code):
    calls = []
    argv = ["enroll", "--server", "http://testserver", "--code", pairing_code, "--windows-user", "kid",
            "--dev"]
    assert cli.main(argv, http_factory=_recording_factory(server, calls)) == 0
    assert calls == [("http://testserver", None)]
    assert _saved_device().ca_path is None
    assert not _pem_path().exists()


def test_enroll_dev_https_with_plain_ca(server, pairing_code, tmp_path, fetched):
    ca = tmp_path / "lab-ca.pem"
    ca.write_text("ca")
    calls = []
    rc = cli.main(_https_argv(pairing_code, "--dev", "--ca", str(ca)),
                  http_factory=_recording_factory(server, calls))
    assert rc == 0 and fetched == []
    assert calls == [("https://testserver", str(ca.resolve()))]


def test_enroll_other_scheme_exit_2(server, pairing_code):
    argv = ["enroll", "--server", "ftp://testserver", "--code", pairing_code, "--windows-user", "kid",
            "--dev"]
    assert cli.main(argv, http_factory=_factory(server)) == 2


def test_enroll_dev_ca_with_cert_sha256_exit_2(server, pairing_code, tmp_path, fetched):
    calls = []
    rc = cli.main(_https_argv(pairing_code, "--dev", "--ca", str(tmp_path / "ca.pem"),
                              "--cert-sha256", _FAKE_SHA),
                  http_factory=_recording_factory(server, calls))
    assert rc == 2 and calls == [] and fetched == []


@pytest.mark.parametrize("url", [
    "https://testserver:99999", "https://testserver:abc", "https://" + "a" * 64 + ".example",
    "https://[::1", "https://",
])
def test_enroll_malformed_server_url_exit_2(server, pairing_code, fetched, url, capsys):
    calls = []
    argv = ["enroll", "--server", url, "--code", pairing_code, "--windows-user", "kid",
            "--cert-sha256", _FAKE_SHA]
    assert cli.main(argv, http_factory=_recording_factory(server, calls)) == 2
    assert calls == [] and fetched == []
    assert "--server" in capsys.readouterr().err


def test_enroll_fetch_unicode_error_exit_3(server, pairing_code, monkeypatch):
    def boom(host, port):
        raise UnicodeError("label too long")

    monkeypatch.setattr(cli, "fetch_server_cert", boom)
    rc = cli.main(_https_argv(pairing_code, "--cert-sha256", _FAKE_SHA), http_factory=_factory(server))
    assert rc == 3
    assert not _pem_path().exists()


def test_enroll_restore_failure_keeps_rc(server, fetched, data_dir, monkeypatch, capsys):
    data_dir.mkdir(parents=True, exist_ok=True)
    _pem_path().write_text("previous")
    real = cli._write_atomic
    writes = []

    def flaky(path, data):
        writes.append(path)
        if len(writes) > 1:
            raise OSError("disk full")
        real(path, data)

    monkeypatch.setattr(cli, "_write_atomic", flaky)
    rc = cli.main(_https_argv("BADCODE1", "--cert-sha256", _FAKE_SHA), http_factory=_factory(server))
    assert rc == 3  # the claim rejection, not the restore failure
    err = capsys.readouterr().err
    assert "could not restore" in err and "disk full" in err


class _ClosingHttp:
    def __init__(self, inner):
        self._inner = inner
        self.closed = False

    def __getattr__(self, name):
        return getattr(self._inner, name)

    def close(self):
        self.closed = True


def test_enroll_requires_admin(server, pairing_code, monkeypatch, capsys):
    monkeypatch.setattr(cli, "is_user_admin", lambda: False)
    called = []
    rc = cli.main(_enroll_argv(pairing_code), http_factory=lambda u, c: called.append(1))
    assert rc == 2 and called == []
    assert "administrator" in capsys.readouterr().err.lower()
    assert not paths.DB_PATH.exists()


def test_enroll_secure_failure_saves_nothing(server, pairing_code, monkeypatch, capsys):
    def fail():
        paths.DB_DIR.mkdir(parents=True, exist_ok=True)  # like the real one: mkdir, then DACL fails
        raise OSError("access denied")

    monkeypatch.setattr(cli, "secure_dirs", fail)
    rc = cli.main(_enroll_argv(pairing_code), http_factory=_factory(server))
    assert rc == 2
    assert not paths.DB_PATH.exists()
    assert "access denied" in capsys.readouterr().err


@pytest.mark.parametrize("pubkey", [None, "AAAA"])
def test_enroll_closes_http_client(server, pairing_code, pubkey):
    holder = []

    def factory(url, ca):
        holder.append(_ClosingHttp(server))
        return holder[0]

    extra = () if pubkey is None else ("--server-pubkey", pubkey)
    cli.main(_enroll_argv(pairing_code, *extra), http_factory=factory)
    assert holder[0].closed


def test_local_groups_passes_full_account_name(monkeypatch):
    import win32net

    seen = []
    monkeypatch.setattr(win32net, "NetUserGetLocalGroups",
                        lambda server, user, *a: seen.append(user) or ["Users"])
    # cli.local_groups is stubbed by the autouse fixture; call the real one.
    assert _REAL_LOCAL_GROUPS(r"PC1\kid") == ["Users"]
    assert seen == [r"PC1\kid"]


def test_install_already_installed_exit_2(monkeypatch, capsys):
    import pywintypes

    def exists():
        raise pywintypes.error(1073, "CreateService", "The specified service already exists.")

    monkeypatch.setattr(cli, "_install_service", exists)
    assert cli.main(["install"]) == 2
    assert "already installed" in capsys.readouterr().err


def test_uninstall_not_installed_exit_2(monkeypatch, capsys):
    import pywintypes

    def missing():
        raise pywintypes.error(1060, "OpenService", "The specified service does not exist.")

    monkeypatch.setattr(cli, "_uninstall_service", missing)
    assert cli.main(["uninstall"]) == 2
    assert "not installed" in capsys.readouterr().err


def test_enroll_rejects_admin_user(server, pairing_code, monkeypatch):
    monkeypatch.setattr(cli, "local_groups", lambda user: ["Users", "Administrators"])
    called = []
    rc = cli.main(_enroll_argv(pairing_code), http_factory=lambda u, c: called.append(1))
    assert rc == 2
    assert called == []


def test_enroll_rejects_unknown_user(server, pairing_code, monkeypatch):
    def boom(user):
        raise LookupError(user)
    monkeypatch.setattr(cli, "local_groups", boom)
    assert cli.main(_enroll_argv(pairing_code), http_factory=_factory(server)) == 2


def test_enroll_server_rejection_exit_3(server, capsys):
    rc = cli.main(_enroll_argv("ZZZZ-ZZZZ"), http_factory=_factory(server))
    assert rc == 3
    assert "error" in capsys.readouterr().err.lower()


def test_is_admin_group_by_name_or_localized_name():
    assert cli.is_admin_group_member(["Users", "administrators"])
    assert cli.is_admin_group_member(["Quản trị viên"], admin_name="Quản trị viên")
    assert not cli.is_admin_group_member(["Users"], admin_name="Administrators")


def test_fingerprint_is_sha256_of_guid_and_name(monkeypatch):
    import hashlib
    monkeypatch.setattr(cli, "machine_guid", lambda: "guid-1")
    monkeypatch.setenv("COMPUTERNAME", "PC1")
    assert cli.fingerprint() == hashlib.sha256(b"guid-1PC1").hexdigest()


def test_status_never_prints_tokens(server, pairing_code, capsys):
    assert cli.main(_enroll_argv(pairing_code), http_factory=_factory(server)) == 0
    capsys.readouterr()
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    dev = _saved_device()
    assert dev.access_token not in out and dev.refresh_token not in out
    for needle in ("enrolled", "kid", "https://testserver", "policy", "queued", "last_successful_sync_at"):
        assert needle in out


def test_status_not_enrolled(capsys):
    assert cli.main(["status"]) == 0
    assert "not enrolled" in capsys.readouterr().out


def _tamper_token():
    """What a DB copied from another machine looks like: the token blob does not decrypt here."""
    import sqlite3
    from ogk_shared import dpapi
    c = sqlite3.connect(str(paths.DB_PATH))
    c.execute("UPDATE device SET access_token=?", (dpapi.to_text(b"not-a-valid-blob"),))
    c.commit()
    c.close()


def test_status_undecryptable_token_says_reenroll(server, pairing_code, capsys):
    """M3: status shows the unenrolled state and the re-enroll hint instead of a traceback."""
    assert cli.main(_enroll_argv(pairing_code), http_factory=_factory(server)) == 0
    _tamper_token()
    capsys.readouterr()
    assert cli.main(["status"]) == 0
    out = capsys.readouterr().out
    assert "device state: unenrolled" in out
    assert "re-enroll" in out


def test_bad_arguments_exit_2(capsys):
    assert cli.main(["enroll", "--server", "x"]) == 2
    assert cli.main(["frobnicate"]) == 2
    assert cli.main([]) == 2


def test_install_requires_admin(monkeypatch, capsys):
    called = []
    monkeypatch.setattr(cli, "is_user_admin", lambda: False)
    monkeypatch.setattr(cli, "_install_service", lambda: called.append(1))
    assert cli.main(["install"]) == 2
    assert cli.main(["uninstall"]) == 2
    assert called == []
    assert "administrator" in capsys.readouterr().err.lower()


def test_install_as_admin_installs_and_secures(monkeypatch, data_dir):
    calls = []
    monkeypatch.setattr(cli, "is_user_admin", lambda: True)
    monkeypatch.setattr(cli, "_install_service", lambda: calls.append("svc"))
    monkeypatch.setattr(cli, "secure_dirs", lambda: calls.append("acl"))
    assert cli.main(["install"]) == 0
    assert calls == ["svc", "acl"]


def test_enroll_secures_db_dir_before_opening_db(server, pairing_code, monkeypatch):
    seen = []

    def secure():
        seen.append(paths.DB_PATH.exists())
        paths.DB_DIR.mkdir(parents=True, exist_ok=True)

    monkeypatch.setattr(cli, "secure_dirs", secure)
    assert cli.main(_enroll_argv(pairing_code), http_factory=_factory(server)) == 0
    assert seen == [False]
    assert paths.DB_PATH.exists()


def test_failure_actions_structure():
    import win32service
    fa = cli.failure_actions()
    assert fa["ResetPeriod"] == 86400
    assert fa["Actions"] == [(win32service.SC_ACTION_RESTART, 5000)] * 3
    assert fa["RebootMsg"] == "" and fa["Command"] == ""


class FakePipe:
    def __init__(self, allowed=None):
        self.sent = []
        self.started = self.stopped = False

    def start(self):
        self.started = True

    def stop(self):
        self.stopped = True

    def send(self, msg):
        self.sent.append(msg)

    def has_client(self):
        return True

    def latest_report(self):
        return None

    hello_received_at = None
    lock_ack_at = None


class FakeSessions:
    def __init__(self, user, dev=False):
        self.user = user

    def child_session(self):
        return SessionInfo(1, False)

    def launch_helper(self, sid):
        pass

    def disconnect(self, sid):
        pass


def test_run_console_one_tick(server, pairing_code, monkeypatch):
    assert cli.main(_enroll_argv(pairing_code), http_factory=_factory(server)) == 0
    pipes = []
    pipe_kwargs = []

    def make_pipe(allowed, **kw):
        pipe_kwargs.append(kw)
        pipes.append(FakePipe())
        return pipes[-1]

    monkeypatch.setattr(service_main, "PipeServer", make_pipe)
    monkeypatch.setattr(service_main, "WtsSessions", FakeSessions)
    monkeypatch.setattr(service_main, "TICK_SEC", 0.05)
    ticks = []
    real_tick = engine_mod.AgentEngine.tick

    def tick(self) -> Decision:
        d = real_tick(self)
        ticks.append(d)
        if len(ticks) == 2:
            signal.raise_signal(signal.SIGINT)  # what Ctrl+C does
        return d

    monkeypatch.setattr(engine_mod.AgentEngine, "tick", tick)
    rc = cli.main(["run-console", "--dev"], http_factory=_factory(server))
    assert rc == 0
    assert len(ticks) >= 2
    assert pipes[0].started and pipes[0].stopped
    assert any(b'"shutdown"' in m for m in pipes[0].sent)
    # M1: the pipe checks clients against the child's current console session
    assert pipe_kwargs[0]["expected_session"]() == 1


def test_run_agent_exits_after_60_consecutive_tick_failures(server, pairing_code, monkeypatch):
    assert cli.main(_enroll_argv(pairing_code), http_factory=_factory(server)) == 0
    monkeypatch.setattr(service_main, "PipeServer", lambda allowed, **kw: FakePipe())
    monkeypatch.setattr(service_main, "WtsSessions", FakeSessions)
    monkeypatch.setattr(service_main, "TICK_SEC", 0.001)
    n = []

    def tick(self):
        n.append(1)
        raise RuntimeError("boom")

    monkeypatch.setattr(engine_mod.AgentEngine, "tick", tick)
    with pytest.raises(SystemExit) as ei:
        service_main.run_agent(threading.Event(), dev=True, http_factory=_factory(server))
    assert ei.value.code == 1
    assert len(n) == 60


def test_run_agent_waits_without_device_and_stops():
    stop = threading.Event()
    t = threading.Thread(target=service_main.run_agent, args=(stop, True),
                         kwargs={"wait_sec": 0.01})
    t.start()
    stop.set()
    t.join(5)
    assert not t.is_alive()


def test_pipe_start_retries_on_squat(monkeypatch):
    import pywintypes

    class Squatted(FakePipe):
        tries = 0

        def start(self):
            Squatted.tries += 1
            if Squatted.tries < 3:
                raise pywintypes.error(231, "CreateNamedPipe", "busy")
            self.started = True

    stop = threading.Event()
    pipe = Squatted()
    assert service_main.start_pipe(pipe, stop, retry_sec=0.001) is True
    assert pipe.started and Squatted.tries == 3


# ---- WTS sessions -------------------------------------------------------

from ogk_agent.service import session as session_mod  # noqa: E402


def test_user_match_strips_domain_and_case():
    assert session_mod.same_user(r"PC\Kid", "kid")
    assert session_mod.same_user("kid", r"DOMAIN\KID")
    assert not session_mod.same_user("kid2", "kid")
    assert not session_mod.same_user("", "kid")


def test_child_session_and_lock_events(monkeypatch):
    s = session_mod.WtsSessions("kid")
    monkeypatch.setattr(s, "_active_session", lambda: 3)
    users = {3: "Kid"}
    monkeypatch.setattr(s, "_user_of", lambda sid: users.get(sid, ""))
    assert s.child_session() == SessionInfo(3, False)
    s.on_session_change(session_mod.WTS_SESSION_LOCK, 3)
    assert s.child_session() == SessionInfo(3, True)
    s.on_session_change(session_mod.WTS_SESSION_UNLOCK, 3)
    assert s.child_session() == SessionInfo(3, False)
    s.on_session_change(session_mod.WTS_SESSION_LOCK, 3)
    s.on_session_change(session_mod.WTS_SESSION_LOGOFF, 3)
    s.on_session_change(session_mod.WTS_SESSION_LOGON, 3)
    assert s.child_session() == SessionInfo(3, False)
    users[3] = "Parent"
    assert s.child_session() is None


def test_child_session_none_without_console(monkeypatch):
    s = session_mod.WtsSessions("kid")
    monkeypatch.setattr(s, "_active_session", lambda: 0xFFFFFFFF)
    assert s.child_session() is None


def test_helper_process_dacl_denies_terminate_to_user():
    import win32con as con
    import win32security

    user_sid = win32security.ConvertStringSidToSid("S-1-5-21-1-2-3-1001")
    sd = session_mod.helper_security_descriptor(user_sid)
    owner = win32security.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner())
    assert owner == "S-1-5-18"
    dacl = sd.GetSecurityDescriptorDacl()
    masks = {}
    for i in range(dacl.GetAceCount()):
        (_typ, _flags), mask, sid = dacl.GetAce(i)
        masks[win32security.ConvertSidToStringSid(sid)] = mask
    assert masks["S-1-5-18"] == con.PROCESS_ALL_ACCESS
    assert masks["S-1-5-32-544"] == con.PROCESS_ALL_ACCESS
    user = masks["S-1-5-21-1-2-3-1001"]
    assert user == session_mod.PROCESS_QUERY_LIMITED_INFORMATION | con.SYNCHRONIZE
    assert not user & con.PROCESS_TERMINATE


def _no_token(monkeypatch):
    import pywintypes

    def fail(sid):
        raise pywintypes.error(1314, "WTSQueryUserToken", "A required privilege is not held.")

    monkeypatch.setattr(session_mod.win32ts, "WTSQueryUserToken", fail)
    started = []
    monkeypatch.setattr(session_mod.subprocess, "Popen", lambda cmd, **kw: started.append(cmd))
    return started


def test_launch_helper_fallback_only_in_dev(monkeypatch):
    started = _no_token(monkeypatch)
    session_mod.WtsSessions("kid", dev=True).launch_helper(1)
    assert started == [session_mod.helper_command(frozen=False)]


def test_launch_helper_no_fallback_in_service(monkeypatch, caplog):
    started = _no_token(monkeypatch)
    session_mod.WtsSessions("kid").launch_helper(1)  # default: not dev
    assert started == []
    assert any(r.levelname == "ERROR" for r in caplog.records)


def test_launch_helper_no_fallback_when_frozen_even_in_dev(monkeypatch):
    started = _no_token(monkeypatch)
    monkeypatch.setattr(session_mod.sys, "frozen", True, raising=False)
    session_mod.WtsSessions("kid", dev=True).launch_helper(1)
    assert started == []


def test_sync_loop_clears_wake_before_running():
    stop = threading.Event()
    wake = threading.Event()
    seen = []

    class S:
        def run_once(self):
            seen.append(wake.is_set())
            if len(seen) == 1:
                wake.set()  # a lock ack arriving during the sync must trigger another run
            else:
                stop.set()
                wake.set()

            class O:
                revoked = unenrolled = False
            return O()

    wake.set()
    t = threading.Thread(target=service_main._sync_loop, args=(S(), stop, wake))
    t.start()
    t.join(5)
    assert not t.is_alive()
    assert seen == [False, False]


def test_helper_command_dev_uses_pythonw():
    cmd = session_mod.helper_command(frozen=False)
    assert cmd[0].lower().endswith("pythonw.exe")
    assert cmd[1:] == ["-m", "ogk_agent.helper.main", "--dev"]
    assert session_mod.helper_command(frozen=True) == [str(paths.HELPER_EXE)]


# ---- ACL ----------------------------------------------------------------

from ogk_agent import acl  # noqa: E402


def test_acl_plan_for_dir_and_db_subdir(tmp_path):
    d = acl.entries_for(tmp_path, is_dir=True, root=tmp_path)
    assert {sid for sid, _, _ in d} == {acl.SID_SYSTEM, acl.SID_ADMINS, acl.SID_USERS}
    users = [e for e in d if e[0] == acl.SID_USERS][0]
    assert users[1] == acl.READ_EXECUTE and users[2]  # inheritable
    db = acl.entries_for(tmp_path / "db", is_dir=True, root=tmp_path)
    assert db == [(acl.SID_SYSTEM, acl.FULL, True), (acl.SID_ADMINS, acl.FULL, True)]
    assert acl.entries_for(tmp_path / "logs", is_dir=True, root=tmp_path) is None
    assert acl.entries_for(tmp_path / "agent.db", is_dir=False, root=tmp_path) is None


def _dacl_sids(path):
    import win32security

    sd = win32security.GetNamedSecurityInfo(
        str(path), win32security.SE_FILE_OBJECT, win32security.DACL_SECURITY_INFORMATION)
    dacl = sd.GetSecurityDescriptorDacl()
    sids = {win32security.ConvertSidToStringSid(dacl.GetAce(i)[2]) for i in range(dacl.GetAceCount())}
    return sids, sd.GetSecurityDescriptorControl()[0]


_USERISH = {"S-1-5-32-545", "S-1-5-4", "S-1-5-11", "S-1-1-0"}  # Users, INTERACTIVE, Auth Users, Everyone


def test_secure_data_dir_real_on_tmp(tmp_path):
    import win32security

    target = tmp_path / "data"
    try:
        acl.secure_data_dir(target)
    except Exception as e:  # pragma: no cover - environment dependent
        pytest.skip(f"cannot set DACL without admin here: {e}")
    try:
        sids, ctl = _dacl_sids(target)
        assert acl.SID_USERS in sids and ctl & win32security.SE_DACL_PROTECTED
        sids, ctl = _dacl_sids(target / "db")
        assert sids == {acl.SID_SYSTEM, acl.SID_ADMINS}
        assert ctl & win32security.SE_DACL_PROTECTED
        # A file SQLite creates later (e.g. agent.db-wal) must inherit no user-readable ACE.
        # Let this test account add files through a NON-inheritable ACE, so it cannot propagate.
        _allow_me(target / "db", inherit=False)
        wal = target / "db" / "agent.db-wal"
        wal.write_bytes(b"secret")
        sids, _ = _dacl_sids(wal)
        assert sids == {acl.SID_SYSTEM, acl.SID_ADMINS}
        assert not sids & _USERISH
    finally:
        for p in (target / "db" / "agent.db-wal", target / "db", target):
            if p.exists():
                _grant_me_full(p)


def _me():
    import win32api
    import win32security

    tok = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    return win32security.GetTokenInformation(tok, win32security.TokenUser)[0]


def _allow_me(path, inherit):
    import ntsecuritycon as con
    import win32security

    sd = win32security.GetNamedSecurityInfo(
        str(path), win32security.SE_FILE_OBJECT, win32security.DACL_SECURITY_INFORMATION)
    dacl = sd.GetSecurityDescriptorDacl()
    flags = (win32security.OBJECT_INHERIT_ACE | win32security.CONTAINER_INHERIT_ACE) if inherit else 0
    dacl.AddAccessAllowedAceEx(win32security.ACL_REVISION, flags, con.FILE_ALL_ACCESS, _me())
    win32security.SetNamedSecurityInfo(
        str(path), win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
        None, None, dacl, None)


def _grant_me_full(path):
    """Give the test user back full control so pytest can clean the tmp dir."""
    import ntsecuritycon as con
    import win32api
    import win32security

    tok = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    me = win32security.GetTokenInformation(tok, win32security.TokenUser)[0]
    dacl = win32security.ACL()
    dacl.AddAccessAllowedAceEx(win32security.ACL_REVISION,
                               win32security.OBJECT_INHERIT_ACE | win32security.CONTAINER_INHERIT_ACE,
                               con.FILE_ALL_ACCESS, me)
    win32security.SetNamedSecurityInfo(
        str(path), win32security.SE_FILE_OBJECT,
        win32security.DACL_SECURITY_INFORMATION | win32security.UNPROTECTED_DACL_SECURITY_INFORMATION,
        None, None, dacl, None)


def test_run_console_unpinned_https_device_stays_offline(data_dir, monkeypatch, caplog, realtime_starts):
    """An SP1-era device (https, no pinned cert) never connects; enforcement keeps ticking."""
    paths.DB_DIR.mkdir(parents=True, exist_ok=True)
    with contextlib.closing(Store(paths.DB_PATH)) as st:
        st.save_device(Device(
            "https://testserver", None, 7, 3, "a", "r", datetime(2026, 12, 7, tzinfo=timezone.utc),
            "pk", datetime(2026, 12, 1, tzinfo=timezone.utc), "enrolled", "kid",
        ))
    monkeypatch.setattr(service_main, "PipeServer", lambda allowed, **kw: FakePipe())
    monkeypatch.setattr(service_main, "WtsSessions", FakeSessions)
    monkeypatch.setattr(service_main, "TICK_SEC", 0.02)
    caplog.set_level(logging.ERROR)
    msg = "device has no pinned certificate; re-enroll with --cert-sha256"
    ticks = []
    real_tick = engine_mod.AgentEngine.tick

    def tick(self) -> Decision:
        d = real_tick(self)
        ticks.append(d)
        logged = any(msg in r.getMessage() for r in caplog.records)
        if (len(ticks) >= 2 and logged) or len(ticks) > 500:
            signal.raise_signal(signal.SIGINT)  # what Ctrl+C does
        return d

    monkeypatch.setattr(engine_mod.AgentEngine, "tick", tick)
    calls = []
    rc = cli.main(["run-console", "--dev"], http_factory=lambda u, c: calls.append((u, c)))
    assert rc == 0
    assert calls == []  # never built a client, so nothing went out unpinned
    assert realtime_starts == []  # no WebSocket either
    assert len(ticks) >= 2
    assert any(msg in r.getMessage() and r.levelno == logging.ERROR for r in caplog.records)
    assert not any("sync failed" in r.getMessage() for r in caplog.records)


@pytest.mark.parametrize("damage", ["missing", "garbage"])
def test_run_console_unreadable_pinned_pem_stays_offline(data_dir, monkeypatch, caplog, realtime_starts,
                                                         damage):
    """I1: a deleted or corrupt pinned PEM must not crash-loop the service; enforcement keeps ticking."""
    paths.DB_DIR.mkdir(parents=True, exist_ok=True)
    pem = paths.DATA_DIR / "pinned_server.pem"
    if damage == "garbage":
        pem.write_text("not a certificate\n", encoding="ascii")
    with contextlib.closing(Store(paths.DB_PATH)) as st:
        st.save_device(Device(
            "https://testserver", str(pem), 7, 3, "a", "r", datetime(2026, 12, 7, tzinfo=timezone.utc),
            "pk", datetime(2026, 12, 1, tzinfo=timezone.utc), "enrolled", "kid",
        ))
    monkeypatch.setattr(service_main, "PipeServer", lambda allowed, **kw: FakePipe())
    monkeypatch.setattr(service_main, "WtsSessions", FakeSessions)
    monkeypatch.setattr(service_main, "TICK_SEC", 0.02)
    caplog.set_level(logging.ERROR)
    msg = "pinned certificate missing or unreadable; re-enroll with --cert-sha256"
    ticks = []
    real_tick = engine_mod.AgentEngine.tick

    def tick(self) -> Decision:
        d = real_tick(self)
        ticks.append(d)
        logged = any(msg in r.getMessage() for r in caplog.records)
        if (len(ticks) >= 2 and logged) or len(ticks) > 500:
            signal.raise_signal(signal.SIGINT)
        return d

    monkeypatch.setattr(engine_mod.AgentEngine, "tick", tick)
    from ogk_agent.net.client import make_http
    rc = cli.main(["run-console", "--dev"], http_factory=make_http)  # the real factory
    assert rc == 0
    assert realtime_starts == []
    assert len(ticks) >= 2
    assert any(msg in r.getMessage() and r.levelno == logging.ERROR for r in caplog.records)
    assert not any("sync failed" in r.getMessage() for r in caplog.records)


def test_run_console_undecryptable_token_keeps_ticking(server, pairing_code, monkeypatch, caplog):
    """M3: a token that cannot be decrypted must not crash-loop the service loop."""
    assert cli.main(_enroll_argv(pairing_code), http_factory=_factory(server)) == 0
    _tamper_token()
    monkeypatch.setattr(service_main, "PipeServer", lambda allowed, **kw: FakePipe())
    monkeypatch.setattr(service_main, "WtsSessions", FakeSessions)
    monkeypatch.setattr(service_main, "TICK_SEC", 0.02)
    caplog.set_level(logging.WARNING)
    ticks = []
    real_tick = engine_mod.AgentEngine.tick

    def tick(self) -> Decision:
        d = real_tick(self)
        ticks.append(d)
        if len(ticks) >= 3:
            signal.raise_signal(signal.SIGINT)
        return d

    monkeypatch.setattr(engine_mod.AgentEngine, "tick", tick)
    rc = cli.main(["run-console", "--dev"], http_factory=_factory(server))
    assert rc == 0
    assert len(ticks) >= 3
    assert not any("tick failed" in r.getMessage() for r in caplog.records)
    assert not any("sync failed" in r.getMessage() for r in caplog.records)
    errs = [r for r in caplog.records
            if "stored device token cannot be decrypted; re-enroll this device" in r.getMessage()]
    assert len(errs) == 1


def test_run_console_starts_realtime_thread(server, pairing_code, monkeypatch, realtime_starts):
    assert cli.main(_enroll_argv(pairing_code), http_factory=_factory(server)) == 0
    monkeypatch.setattr(service_main, "PipeServer", lambda allowed, **kw: FakePipe())
    monkeypatch.setattr(service_main, "WtsSessions", FakeSessions)
    monkeypatch.setattr(service_main, "TICK_SEC", 0.02)
    made = []

    class FakeRealtime:
        def __init__(self, api, store, tclock, wake, *, ssl_context, stop):
            made.append(self)
            self.api, self.store, self.wake, self.ssl_context, self.stop = api, store, wake, ssl_context, stop
            self.ran = threading.Event()

        def run(self):
            self.ran.set()
            self.stop.wait()

    monkeypatch.setattr(service_main, "start_realtime", _REAL_START_REALTIME)
    monkeypatch.setattr(service_main, "RealtimeClient", FakeRealtime)
    monkeypatch.setattr(service_main, "pinned_context", lambda pem: ("CTX", pem))
    seen = {}
    ticks = []
    real_tick = engine_mod.AgentEngine.tick

    def tick(self) -> Decision:
        d = real_tick(self)
        ticks.append(d)
        if made and made[0].ran.is_set() and "thread" not in seen:
            seen["thread"] = [t for t in threading.enumerate() if t.name == "ogk-realtime"]
        if "thread" in seen or len(ticks) > 500:
            signal.raise_signal(signal.SIGINT)
        return d

    monkeypatch.setattr(engine_mod.AgentEngine, "tick", tick)
    rc = cli.main(["run-console", "--dev"], http_factory=_factory(server))
    assert rc == 0
    assert len(made) == 1
    rt = made[0]
    assert rt.ssl_context == ("CTX", str(paths.DATA_DIR / "pinned_server.pem"))
    assert len(seen["thread"]) == 1 and seen["thread"][0].daemon
    assert rt.stop.is_set()
    seen["thread"][0].join(2)
    assert not seen["thread"][0].is_alive()  # stopped and joined with the agent


def test_cli_hash_prints_sha256(tmp_path, capsys):
    f = tmp_path / "Notepad.EXE"
    f.write_bytes(b"abc")
    assert cli.main(["hash", str(f)]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out == [f"sha256: {hashlib.sha256(b'abc').hexdigest()}", "name: notepad.exe"]


def test_cli_hash_missing_file_exits_2(tmp_path, capsys):
    assert cli.main(["hash", str(tmp_path / "nope.exe")]) == 2
    assert capsys.readouterr().err


def test_dns_restore_requires_admin(monkeypatch, capsys):
    monkeypatch.setattr(cli, "is_user_admin", lambda: False)
    assert cli.main(["dns-restore"]) == 2
    assert "Administrator" in capsys.readouterr().err


def test_dns_restore_puts_dns_back(monkeypatch, tmp_path):
    from test_dnsconfig import FakeNet, ad
    from ogk_agent.service.dnsconfig import DnsGuard

    net = FakeNet([ad(1)])
    state = tmp_path / "dns_saved.json"
    DnsGuard(net, state, probe=lambda: True).apply()
    assert net.rows[0]["servers"] == ["127.0.0.1"]
    monkeypatch.setattr(cli, "is_user_admin", lambda: True)
    monkeypatch.setattr(cli, "PowerShellNet", lambda: net)
    monkeypatch.setattr(cli, "dns_state_path", lambda: state)
    assert cli.main(["dns-restore"]) == 0
    assert net.rows[0]["servers"] == ["192.168.1.1"]
