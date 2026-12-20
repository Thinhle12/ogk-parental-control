

def test_format_blocked_text():
    from ogk_agent.helper.overlay import format_blocked_text
    assert "game.exe" in format_blocked_text("game.exe") and "ba mẹ" in format_blocked_text("x")


def test_today_lines_are_simple_vietnamese():
    from ogk_agent.helper.overlay import today_lines
    d = {"ok": True, "total_sec": 6000, "blocked": 3, "apps": [["chrome.exe", 3600]], "domains": [["wikipedia.org", 2]],
         "audit": [["2026-12-08T03:26:00Z", "parent", "policy.create"]]}
    text = "\n".join(t for _, t in today_lines(d))
    assert "1 giờ 40 phút" in text and "chrome.exe" in text and "wikipedia.org" in text and "3 lần" in text


def test_today_lines_when_unavailable_or_empty():
    from ogk_agent.helper.overlay import today_lines
    assert "Chưa lấy được dữ liệu" in today_lines({"ok": False})[0][1]
    empty = {"ok": True, "total_sec": 0, "blocked": 0, "apps": [], "domains": [], "audit": []}
    assert "chưa dùng" in "\n".join(t for _, t in today_lines(empty)).lower()


def test_audit_sentences_are_plain():
    from ogk_agent.helper.overlay import audit_sentence
    assert audit_sentence(["2026-12-08T03:26:00Z", "parent", "policy.create"]).startswith("Ba mẹ đã")
    assert "policy.create" not in audit_sentence(["2026-12-08T03:26:00Z", "parent", "policy.create"])
    assert audit_sentence(["2026-12-08T03:26:00Z", "system", "weird.thing"])  # unknown action still readable


def test_parse_request_minutes():
    from ogk_agent.helper.overlay import parse_request_minutes

    assert parse_request_minutes(" 15 ") == 15 and parse_request_minutes("240") == 240
    for bad in ("", "0", "241", "-5", "1.5", "abc", "١٢", "1e2"):
        assert parse_request_minutes(bad) is None


def test_format_countdown():
    from ogk_agent.helper.overlay import format_countdown

    assert format_countdown("allowed", 3725) == "01:02:05"
    assert format_countdown("grace", 0) == "00:00:00"
    assert format_countdown("allowed", -4) == "00:00:00"
    assert format_countdown("allowed", None) == "Không giới hạn"
    assert format_countdown("locked", 100) == "Máy đang khóa"


def test_blocked_text_gives_the_reason_per_group():
    from ogk_agent.helper.overlay import BLOCK_HINT, format_blocked_text

    t = format_blocked_text("roblox.exe", "game")
    assert "«roblox.exe»" in t and "trò chơi" in t and BLOCK_HINT in t
    assert "mạng xã hội" in format_blocked_text("a.exe", "social")
    assert "không phù hợp" in format_blocked_text("a.exe", "restricted")
    assert "danh sách chặn" in format_blocked_text("a.exe", None)
    assert "đổi tên" in format_blocked_text("a.exe", "game", by_hash=True)
    assert "đổi tên" not in format_blocked_text("a.exe", "game")


def test_blocked_site_notice_says_it_is_not_a_network_error():
    from ogk_agent.helper.overlay import format_blocked_text

    t = format_blocked_text("facebook.com", "social", site=True)
    assert "facebook.com" in t and "không phải do lỗi mạng" in t and "mạng xã hội" in t
    assert "chặn nhầm" in t  # points to the request button
    assert "ba mẹ" in format_blocked_text("x.org", None, site=True)
