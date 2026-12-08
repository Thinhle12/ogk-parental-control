

def test_format_blocked_text():
    from ogk_agent.helper.overlay import format_blocked_text
    assert "game.exe" in format_blocked_text("game.exe") and "phụ huynh" in format_blocked_text("x")
