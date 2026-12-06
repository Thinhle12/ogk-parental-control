from datetime import datetime, timezone
from typing import Annotated

from pydantic import PlainSerializer


def _to_utc_z(d: datetime) -> str:
    """DB datetimes are naive UTC; emit them as explicit UTC ('Z') so clients don't read them as local time."""
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


UtcDatetime = Annotated[datetime, PlainSerializer(_to_utc_z, return_type=str, when_used="json")]
