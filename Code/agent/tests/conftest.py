from datetime import datetime, timedelta, timezone

from ogk_agent.core.clock import Clock


class FakeClock(Clock):
    def __init__(self, wall: datetime, mono: float = 1000.0):
        self._wall = wall
        self._mono = mono

    def monotonic(self) -> float:
        return self._mono

    def wall(self) -> datetime:
        return self._wall

    def advance(self, sec: float) -> None:
        self._mono += sec
        self._wall += timedelta(seconds=sec)

    def set_wall(self, dt: datetime) -> None:
        self._wall = dt


pytest_plugins = ["server_fixtures"]
