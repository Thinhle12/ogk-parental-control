"""Helper-process health tracking (pure logic)."""
from __future__ import annotations

LAUNCH_LIMIT = 3
LAUNCH_WINDOW_SEC = 120
RETRY_AFTER_SEC = 300


class HelperHealth:
    def __init__(self) -> None:
        self._launches: list[float] = []
        self._disabled_at: float | None = None

    def on_launch(self, mono: float) -> None:
        self._launches.append(mono)
        if self._disabled_at is not None:
            self._disabled_at = mono  # a retry attempt; wait another full period
            return
        recent = [t for t in self._launches if mono - t <= LAUNCH_WINDOW_SEC]
        self._launches = recent
        if len(recent) >= LAUNCH_LIMIT:
            self._disabled_at = mono

    def on_hello(self, mono: float) -> None:
        self._launches.clear()
        self._disabled_at = None

    def tray_ok(self, mono: float) -> bool:
        return self._disabled_at is None

    def should_retry(self, mono: float) -> bool:
        return (
            self._disabled_at is not None
            and mono - self._disabled_at >= RETRY_AFTER_SEC
        )
