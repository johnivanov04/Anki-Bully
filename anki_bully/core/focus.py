"""Application focus-loss detection with a grace period.

Pure state machine: the integration layer reports when Anki as a whole
becomes inactive or active again. Moving between Anki's own windows doesn't
change the application state, so it never counts. Nothing about other
applications is ever observed.
"""

from __future__ import annotations


class FocusLossDetector:
    """Reports one focus-loss per uninterrupted absence of at least ``grace_seconds``."""

    def __init__(self, grace_seconds: float) -> None:
        if grace_seconds <= 0:
            raise ValueError("grace_seconds must be positive")
        self.grace_seconds = grace_seconds
        self._away_since: float | None = None
        self._reported = False

    @property
    def away_since(self) -> float | None:
        return self._away_since

    @property
    def is_away(self) -> bool:
        return self._away_since is not None

    @property
    def reported(self) -> bool:
        """The current absence has reached the grace period and been reported."""
        return self._away_since is not None and self._reported

    def lost(self, now: float) -> None:
        """Anki stopped being the active application. Repeated calls are ignored."""
        if self._away_since is None:
            self._away_since = now
            self._reported = False

    def regained(self, now: float) -> float | None:
        """Anki is active again. Returns how long it was away, or ``None`` if it wasn't."""
        if self._away_since is None:
            return None
        away = now - self._away_since
        self._away_since = None
        self._reported = False
        return away

    def check(self, now: float) -> float | None:
        """Seconds away, the first time an absence reaches the grace period; else ``None``."""
        if self._away_since is None or self._reported:
            return None
        away = now - self._away_since
        if away < self.grace_seconds:
            return None
        self._reported = True
        return away
