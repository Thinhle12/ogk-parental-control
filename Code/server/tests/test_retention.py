import asyncio
from datetime import timedelta

from sqlalchemy import select

from app import clock
from app.models import Event
from app.services import retention_service


def _event(device, ts, key):
    return Event(
        device_id=device.id, child_id=device.child_id, ts=ts, type="app_start",
        subject="x", duration_sec=1, idempotency_key=key,
    )


def test_purge_old_events_90_days(db, device, frozen_now):
    now = clock.utcnow()
    db.add_all([
        _event(device, now - timedelta(days=91), "old-key-0001"),
        _event(device, now - timedelta(days=89), "new-key-0001"),
    ])
    db.commit()
    assert retention_service.purge_old_events(db) == 1
    assert [e.idempotency_key for e in db.scalars(select(Event))] == ["new-key-0001"]


def test_retention_loop_survives_errors_and_cancels():
    calls = []

    def factory():
        calls.append(1)
        raise RuntimeError("boom")

    async def run():
        task = asyncio.create_task(retention_service.retention_loop(factory, 90, interval_sec=0.01))
        await asyncio.sleep(0.1)
        assert not task.done()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        return task.cancelled()

    assert asyncio.run(run()) is True
    assert len(calls) >= 2
