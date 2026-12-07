import signal
import threading

import pytest

from ogk_agent import cli, paths
from ogk_agent.core.enforcer import Decision
from ogk_agent.service import engine as engine_mod
from ogk_agent.service import main as service_main
from ogk_agent.service.engine import SessionInfo
from ogk_agent.store.repo import Store


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    d = tmp_path / "ogkdata"
    monkeypatch.setenv("OGK_DATA_DIR", str(d))
    monkeypatch.setattr(cli, "local_groups", lambda user: ["Users"])
    monkeypatch.setattr(cli, "is_user_admin", lambda: False)
    # Real DACLs would lock the test user out of its own tmp dir; covered by the acl tests.
    monkeypatch.setattr(cli, "secure_dirs", lambda: paths.DB_DIR.mkdir(parents=True, exist_ok=True))
    return d


def _enroll_argv(code, *extra):
    return ["enroll", "--server", "https://testserver", "--code", code, "--windows-user", "kid",
            *extra]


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
    dev = Store(paths.DB_PATH).get_device()
    assert dev.state == "enrolled"
    assert dev.server_pubkey_b64 == server.server_pubkey
    assert dev.windows_user == "kid"
    assert dev.server_url == "https://testserver"
    out = capsys.readouterr().out
    assert str(dev.device_id) in out and str(dev.child_id) in out
    assert dev.access_token not in out and dev.refresh_token not in out


def test_enroll_rejects_pubkey_mismatch(server, pairing_code, data_dir):
    rc = cli.main(_enroll_argv(pairing_code, "--server-pubkey", "AAAA"),
                  http_factory=_factory(server))
    assert rc == 3
    assert not paths.DB_PATH.exists() or Store(paths.DB_PATH).get_device() is None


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
    dev = Store(paths.DB_PATH).get_device()
    assert dev.access_token not in out and dev.refresh_token not in out
    for needle in ("enrolled", "kid", "https://testserver", "policy", "queued", "last_successful_sync_at"):
        assert needle in out


def test_status_not_enrolled(capsys):
    assert cli.main(["status"]) == 0
    assert "not enrolled" in capsys.readouterr().out


def test_bad_arguments_exit_2(capsys):
    assert cli.main(["enroll", "--server", "x"]) == 2
    assert cli.main(["frobnicate"]) == 2
    assert cli.main([]) == 2


def test_install_requires_admin(monkeypatch, capsys):
    called = []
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
    monkeypatch.setattr(service_main, "PipeServer", lambda allowed: pipes.append(FakePipe()) or pipes[-1])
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


def test_run_agent_exits_after_60_consecutive_tick_failures(server, pairing_code, monkeypatch):
    assert cli.main(_enroll_argv(pairing_code), http_factory=_factory(server)) == 0
    monkeypatch.setattr(service_main, "PipeServer", lambda allowed: FakePipe())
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
