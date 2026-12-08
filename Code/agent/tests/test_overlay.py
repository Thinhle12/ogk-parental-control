

def test_format_blocked_text():
    from ogk_agent.helper.overlay import format_blocked_text
    assert "game.exe" in format_blocked_text("game.exe") and "phụ huynh" in format_blocked_text("x")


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
