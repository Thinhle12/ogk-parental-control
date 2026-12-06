from datetime import datetime, timezone


def utcnow() -> datetime:
    """Naive UTC now. Import as `from app import clock` so tests can monkeypatch."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
