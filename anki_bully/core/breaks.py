"""Intentional break mode.

A break is a period the user has announced in advance, from the menu, in
which distraction detection and interventions are suspended. It ends when
its duration expires or when the user resumes early.

The timer holds a single deadline and takes the current monotonic time as an
argument instead of owning a clock. That lets the integration layer keep one
instance across reconfiguration, so a break survives saving the config. Break
state is never persisted.
"""

from __future__ import annotations

import math

BREAK_MINUTES = (1, 5, 10)
"""Break lengths offered in the menu."""
MAX_BREAK_SECONDS = 3600.0


class BreakTimer:
    def __init__(self) -> None:
        self._ends_at: float | None = None
        self._started_at: float | None = None

    def start(self, now: float, seconds: float) -> None:
        """Start a break, replacing any break in progress."""
        if not math.isfinite(seconds) or not 0 < seconds <= MAX_BREAK_SECONDS:
            raise ValueError(f"break length must be in (0, {MAX_BREAK_SECONDS:g}] seconds")
        self._started_at = now
        self._ends_at = now + seconds

    def end(self) -> bool:
        """End the break early. Returns ``False`` if no break was set."""
        was_set = self._ends_at is not None
        self._ends_at = None
        self._started_at = None
        return was_set

    def is_set(self) -> bool:
        """A break was started and hasn't been ended or collected yet (it may have expired)."""
        return self._ends_at is not None

    def active(self, now: float) -> bool:
        """A break is in progress at ``now`` (started and not yet expired)."""
        return self._ends_at is not None and now < self._ends_at

    def remaining(self, now: float) -> float | None:
        """Seconds left, or ``None`` if no break is in progress."""
        if self._ends_at is None or now >= self._ends_at:
            return None
        return self._ends_at - now

    def elapsed(self, now: float) -> float | None:
        """Seconds since the break started, or ``None`` if none was set."""
        return None if self._started_at is None else now - self._started_at

    def collect_expired(self, now: float) -> bool:
        """Return ``True`` once when a set break has expired, and clear it."""
        if self._ends_at is None or now < self._ends_at:
            return False
        self.end()
        return True
