from datetime import datetime, timedelta, timezone

from conftest import FakeClock
from ogk_agent.core.clock import ClockAnchor, TrustedClock

T = datetime(2026, 12, 7, 10, 0, tzinfo=timezone.utc)
H3 = timedelta(hours=3)


def test_synced_clock_ignores_wall_changes():
    c = FakeClock(T)
    tc = TrustedClock(c, "a", None)
    tc.sync(T)
    c._wall = T - H3
    c._mono += 10
    assert tc.now() == T + timedelta(seconds=10)
    assert tc.has_server_sync


def test_backward_jump_detected_once():
    c = FakeClock(T)
    tc = TrustedClock(c, "a", None)
    assert tc.check_wall_jump() is False
    c.set_wall(T - H3)
    assert tc.check_wall_jump() is True
    assert tc.check_wall_jump() is False


def test_forward_jump_ignored_and_detected():
    c = FakeClock(T)
    tc = TrustedClock(c, "a", None)
    tc.sync(T)
    d = tc.local_now().date()
    c.set_wall(T + H3)
    assert tc.now() == T
    assert tc.local_now().date() == d
    assert tc.check_wall_jump() is True


def test_reboot_never_goes_back():
    anchor = ClockAnchor(T, 5000.0, "a", T)
    c = FakeClock(T - H3, mono=10.0)
    tc = TrustedClock(c, "b", anchor)
    assert tc.now() == T
    c.advance(5)
    assert tc.now() == T + timedelta(seconds=5)


def test_same_boot_reuses_anchor():
    anchor = ClockAnchor(T, 1000.0, "a", T)
    c = FakeClock(T + H3, mono=1060.0)
    tc = TrustedClock(c, "a", anchor)
    assert tc.now() == T + timedelta(seconds=60)
    assert tc.has_server_sync


def test_local_now_is_vietnam():
    c = FakeClock(datetime(2026, 12, 7, 17, 30, tzinfo=timezone.utc))
    tc = TrustedClock(c, "a", None)
    ln = tc.local_now()
    assert ln.hour == 0 and ln.date().isoformat() == "2026-12-08"


def test_anchor_roundtrip():
    c = FakeClock(T)
    tc = TrustedClock(c, "a", None)
    tc.sync(T)
    c.advance(30)
    a = tc.anchor()
    assert a.server_time == T and a.last_trusted_now == T + timedelta(seconds=30)


def test_now_is_consistent_when_sync_interleaves():
    # I3: sync() runs on the sync thread while the tick thread is inside now().
    # now() must use one consistent (server_time, monotonic_at_sync) pair.
    import threading

    class InterleavingClock(FakeClock):
        hook = None

        def monotonic(self):
            h, self.hook = self.hook, None
            if h is not None:
                h()
            return super().monotonic()

    c = InterleavingClock(T)
    tc = TrustedClock(c, "a", None)
    c.advance(10)
    server = T + H3
    threads = []

    def hook():
        th = threading.Thread(target=tc.sync, args=(server,))
        th.start()
        th.join(0.2)
        threads.append(th)

    c.hook = hook
    got = tc.now()
    threads[0].join(2)
    assert got in (T + timedelta(seconds=10), server)
    assert tc.now() == server
