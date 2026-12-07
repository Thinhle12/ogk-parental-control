from ogk_agent.core.supervisor import HelperHealth


def test_three_failed_launches_disable_tray():
    h = HelperHealth()
    assert h.tray_ok(0)
    h.on_launch(0)
    h.on_launch(40)
    assert h.tray_ok(41)
    h.on_launch(80)
    assert not h.tray_ok(81)


def test_launches_outside_window_do_not_disable():
    h = HelperHealth()
    h.on_launch(0)
    h.on_launch(100)
    h.on_launch(200)
    assert h.tray_ok(201)


def test_hello_resets():
    h = HelperHealth()
    for t in (0, 10, 20):
        h.on_launch(t)
    assert not h.tray_ok(21)
    h.on_hello(22)
    assert h.tray_ok(23) and not h.should_retry(1000)


def test_retry_after_300s():
    h = HelperHealth()
    for t in (0, 10, 20):
        h.on_launch(t)
    assert not h.tray_ok(21)
    assert not h.should_retry(100)
    assert not h.should_retry(319)
    assert h.should_retry(320)
