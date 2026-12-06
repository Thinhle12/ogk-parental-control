from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import ChildRequest, Event
from ogk_shared.enums import EventType

TOP_N = 10


def _to_naive_utc(local_midnight: datetime) -> datetime:
    return local_midnight.astimezone(timezone.utc).replace(tzinfo=None)


def summary(db: Session, child_id: int, range_: Literal["day", "week"], tz: str, now: datetime) -> dict:
    """Usage summary. `now` is naive UTC; days are local days in `tz`. Sums app_stop durations only."""
    zone = ZoneInfo(tz)
    today = now.replace(tzinfo=timezone.utc).astimezone(zone).date()
    days = [today - timedelta(days=i) for i in range(6 if range_ == "week" else 0, -1, -1)]
    start = _to_naive_utc(datetime.combine(days[0], time.min, zone))
    end = _to_naive_utc(datetime.combine(today + timedelta(days=1), time.min, zone))
    in_range = (Event.child_id == child_id, Event.ts >= start, Event.ts < end)

    totals: dict[date, int] = {d: 0 for d in days}
    for ts, dur in db.execute(
        select(Event.ts, Event.duration_sec).where(*in_range, Event.type == EventType.app_stop.value)
    ):
        local_day = ts.replace(tzinfo=timezone.utc).astimezone(zone).date()
        totals[local_day] += dur or 0

    app_total = func.coalesce(func.sum(Event.duration_sec), 0)
    top_apps = db.execute(
        select(Event.subject, app_total.label("t"))
        .where(*in_range, Event.type == EventType.app_stop.value)
        .group_by(Event.subject)
        .order_by(app_total.desc(), Event.subject)
        .limit(TOP_N)
    ).all()

    dom_count = func.count()
    top_domains = db.execute(
        select(Event.subject, dom_count.label("c"))
        .where(*in_range, Event.type == EventType.domain_query.value)
        .group_by(Event.subject)
        .order_by(dom_count.desc(), Event.subject)
        .limit(TOP_N)
    ).all()

    blocked = db.scalar(
        select(func.count()).where(
            *in_range, Event.type.in_([EventType.blocked_app.value, EventType.blocked_domain.value])
        )
    )

    recent = db.scalars(
        select(ChildRequest)
        .where(ChildRequest.child_id == child_id)
        .order_by(ChildRequest.created_at.desc(), ChildRequest.id.desc())
        .limit(TOP_N)
    ).all()

    return {
        "range": range_,
        "buckets": [{"date": d.isoformat(), "total_sec": totals[d]} for d in days],
        "top_apps": [{"subject": s, "total_sec": int(t)} for s, t in top_apps],
        "top_domains": [{"subject": s, "count": c} for s, c in top_domains],
        "blocked_count": blocked or 0,
        "recent_requests": [
            {
                "id": r.id,
                "type": r.type,
                "status": r.status,
                "message": r.message,
                "response_message": r.response_message,
                "created_at": r.created_at,
            }
            for r in recent
        ],
    }
