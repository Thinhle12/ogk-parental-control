from datetime import datetime

from ogk_agent.core.clock import LOCAL_TZ
from ogk_agent.core.schedule import is_allowed, next_allowed_start, next_block_start, slot_of


def L(y, m, d, h, mi):
    return datetime(y, m, d, h, mi, tzinfo=LOCAL_TZ)


# 2026-12-07 is a Monday
MON = (2026, 12, 7)
TUE = (2026, 12, 8)
WED = (2026, 12, 9)
SUN = (2026, 12, 13)


def grid(v):
    return [[v] * 48 for _ in range(7)]


def test_slot_monday_0000():
    assert slot_of(L(*MON, 0, 0)) == (0, 0)


def test_slot_sunday_2359():
    assert slot_of(L(*SUN, 23, 59)) == (6, 47)


def test_slot_half_hour():
    assert slot_of(L(*WED, 14, 30)) == (2, 29)
    assert slot_of(L(*WED, 14, 29)) == (2, 28)


def test_slot_converts_utc_to_local():
    from datetime import timezone
    assert slot_of(datetime(2026, 12, 7, 17, 0, tzinfo=timezone.utc)) == (1, 0)


def test_is_allowed():
    s = grid(False)
    s[1][10] = True
    assert is_allowed(s, L(*TUE, 5, 15))
    assert not is_allowed(s, L(*TUE, 5, 30))


def test_next_block_start_same_day():
    s = grid(False)
    for i in range(40):
        s[1][i] = True
    assert next_block_start(s, L(*TUE, 19, 10)) == L(*TUE, 20, 0)


def test_next_block_start_when_blocked_returns_local():
    s = grid(False)
    t = L(*TUE, 19, 10)
    assert next_block_start(s, t) == t


def test_next_block_start_wraps_week():
    s = grid(True)
    s[0][0] = False
    assert next_block_start(s, L(*SUN, 23, 50)) == L(2026, 12, 14, 0, 0)


def test_all_allowed_returns_none():
    assert next_block_start(grid(True), L(*TUE, 9, 0)) is None


def test_next_allowed_start_after_block():
    s = grid(False)
    s[1][20] = True
    assert next_allowed_start(s, L(*TUE, 3, 0)) == L(*TUE, 10, 0)
    assert next_allowed_start(s, L(*TUE, 10, 10)) == L(*TUE, 10, 10)
    assert next_allowed_start(s, L(*TUE, 10, 30)) == L(2026, 12, 15, 10, 0)


def test_next_allowed_start_all_blocked_none():
    assert next_allowed_start(grid(False), L(*TUE, 9, 0)) is None
