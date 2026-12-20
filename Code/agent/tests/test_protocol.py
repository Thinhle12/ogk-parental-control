import json

import pytest

from ogk_agent.ipc.protocol import (
    HELPER_TO_SERVICE,
    PIPE_NAME,
    SERVICE_TO_HELPER,
    ProtocolError,
    decode,
    encode,
    validate_report,
)


def test_constants():
    assert PIPE_NAME == r"\\.\pipe\ogk-agent"
    assert SERVICE_TO_HELPER == {"state", "warn", "toast", "shutdown", "blocked", "today"}
    assert HELPER_TO_SERVICE == {"hello", "report", "ack", "view_today", "child_request"}


def test_roundtrip():
    raw = encode("report", idle_sec=12, fg_process="chrome.exe")
    assert raw.endswith(b"\n")
    assert raw.count(b"\n") == 1
    msg = decode(raw, HELPER_TO_SERVICE)
    assert msg == {"v": 1, "type": "report", "idle_sec": 12, "fg_process": "chrome.exe"}


def test_roundtrip_unicode_toast():
    raw = encode("toast", text="Phụ huynh cộng thêm giờ")
    assert decode(raw, SERVICE_TO_HELPER)["text"] == "Phụ huynh cộng thêm giờ"


def test_encode_rejects_unknown_type_and_reserved_fields():
    with pytest.raises(ProtocolError):
        encode("bogus")
    with pytest.raises(ProtocolError):
        encode("toast", v=2)
    with pytest.raises(ProtocolError):
        encode("toast", text="x" * 5000)


def test_rejects_wrong_version():
    for v in (2, 0, "1", True, None):
        line = json.dumps({"v": v, "type": "hello"}).encode() + b"\n"
        with pytest.raises(ProtocolError):
            decode(line, HELPER_TO_SERVICE)
    with pytest.raises(ProtocolError):
        decode(b'{"type": "hello"}\n', HELPER_TO_SERVICE)


def test_rejects_unknown_type():
    with pytest.raises(ProtocolError):
        decode(b'{"v": 1, "type": "bogus"}\n', HELPER_TO_SERVICE)
    # Valid type, wrong direction.
    with pytest.raises(ProtocolError):
        decode(encode("state", mode="allowed"), HELPER_TO_SERVICE)
    with pytest.raises(ProtocolError):
        decode(b'{"v": 1}\n', HELPER_TO_SERVICE)


def test_rejects_garbage():
    for line in (b"not json\n", b"[1, 2]\n", b"\xff\xfe\n", b"\n"):
        with pytest.raises(ProtocolError):
            decode(line, HELPER_TO_SERVICE)


def test_rejects_oversize():
    pad = "x" * 5000
    line = json.dumps({"v": 1, "type": "report", "pad": pad}).encode() + b"\n"
    with pytest.raises(ProtocolError):
        decode(line, HELPER_TO_SERVICE)
    # Exactly at the limit is fine.
    base = json.dumps({"v": 1, "type": "ack", "what": ""}).encode()
    line = json.dumps({"v": 1, "type": "ack", "what": "a" * (4096 - len(base))}).encode()
    assert len(line) == 4096
    assert decode(line + b"\n", HELPER_TO_SERVICE)["type"] == "ack"


def test_protocol_error_is_value_error():
    assert issubclass(ProtocolError, ValueError)


def test_validate_report_bounds():
    assert validate_report({"idle_sec": 0, "fg_process": None}) == (0, None)
    assert validate_report({"idle_sec": 10**7, "fg_process": "a.exe"}) == (10**7, "a.exe")
    assert validate_report({"idle_sec": 5}) == (5, None)
    assert validate_report({"idle_sec": 1, "fg_process": "x" * 260}) == (1, "x" * 260)
    for bad in (
        {"idle_sec": -1, "fg_process": None},
        {"idle_sec": 10**7 + 1, "fg_process": None},
        {"idle_sec": 1.5, "fg_process": None},
        {"idle_sec": True, "fg_process": None},
        {"idle_sec": "3", "fg_process": None},
        {"fg_process": None},
        {"idle_sec": 1, "fg_process": "x" * 261},
        {"idle_sec": 1, "fg_process": 42},
    ):
        with pytest.raises(ProtocolError):
            validate_report(bad)


def test_encode_blocked_roundtrip():
    raw = encode("blocked", app="game.exe")
    assert decode(raw, SERVICE_TO_HELPER) == {"v": 1, "type": "blocked", "app": "game.exe"}


@pytest.mark.parametrize("app", ["", "x" * 261, 5, None])
def test_encode_blocked_rejects_bad_app(app):
    with pytest.raises(ProtocolError):
        encode("blocked", app=app)


def test_blocked_only_service_to_helper():
    raw = encode("blocked", app="a.exe")
    with pytest.raises(ProtocolError):
        decode(raw, HELPER_TO_SERVICE)


GOOD_TODAY = {"ok": True, "total_sec": 6000, "blocked": 3, "apps": [["chrome.exe", 3600]], "domains": [["wikipedia.org", 2]],
              "audit": [["2026-12-08T03:26:00Z", "parent", "policy.create"]]}


def test_view_today_and_today_directions():
    assert decode(encode("view_today"), HELPER_TO_SERVICE)["type"] == "view_today"
    with pytest.raises(ProtocolError):
        decode(encode("view_today"), SERVICE_TO_HELPER)
    assert decode(encode("today", **GOOD_TODAY), SERVICE_TO_HELPER)["total_sec"] == 6000


def test_today_not_ok_is_valid_and_small():
    from ogk_agent.ipc.protocol import validate_today
    assert validate_today({"ok": False}) == {"ok": False}


@pytest.mark.parametrize("bad", [
    {"ok": "yes"}, {**GOOD_TODAY, "total_sec": -1}, {**GOOD_TODAY, "total_sec": True}, {**GOOD_TODAY, "blocked": "3"},
    {**GOOD_TODAY, "apps": [["x" * 61, 1]]}, {**GOOD_TODAY, "apps": [["a", 1]] * 6}, {**GOOD_TODAY, "apps": [["a"]]},
    {**GOOD_TODAY, "domains": "wikipedia.org"}, {**GOOD_TODAY, "audit": [["t", "p"]]}, {**GOOD_TODAY, "audit": [["t" * 41, "p", "a"]]},
])
def test_today_rejects_bad_payloads(bad):
    with pytest.raises(ProtocolError):
        encode("today", **bad)


def test_today_message_fits_one_pipe_line():
    full = {"ok": True, "total_sec": 86400, "blocked": 9999, "apps": [["a" * 60, 86400]] * 5,
            "domains": [["d" * 60, 9999]] * 5, "audit": [["2026-12-08T03:26:00.123456Z", "parent", "a" * 60]] * 5}
    assert len(encode("today", **full)) < 4096


def test_child_request_validation():
    from ogk_agent.ipc.protocol import validate_child_request

    assert validate_child_request({"kind": "extend_time", "minutes": 30, "message": "m"}) == ("extend_time", 30, "m")
    assert validate_child_request({"kind": "unblock_mistake", "message": ""}) == ("unblock_mistake", None, "")
    for bad in (
        {"kind": "lock", "message": ""},
        {"kind": "extend_time", "message": ""},
        {"kind": "extend_time", "minutes": 0, "message": ""},
        {"kind": "extend_time", "minutes": 241, "message": ""},
        {"kind": "extend_time", "minutes": True, "message": ""},
        {"kind": "extend_time", "minutes": 5, "message": "x" * 301},
        {"kind": "extend_time", "minutes": 5, "message": 7},
    ):
        with pytest.raises(ProtocolError):
            validate_child_request(bad)
    with pytest.raises(ProtocolError):
        encode("child_request", kind="extend_time", minutes=0, message="")


def test_blocked_site_flag_roundtrip_and_validation():
    raw = encode("blocked", app="facebook.com", category="social", site=True)
    assert decode(raw, SERVICE_TO_HELPER)["site"] is True
    with pytest.raises(ProtocolError):
        encode("blocked", app="facebook.com", site="yes")
