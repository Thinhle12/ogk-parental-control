from datetime import datetime

from sqlalchemy.orm import DeclarativeBase

from app import clock


class Base(DeclarativeBase):
    pass


def utcnow_default() -> datetime:
    """Column default; resolves clock.utcnow at insert time so monkeypatching works."""
    return clock.utcnow()
