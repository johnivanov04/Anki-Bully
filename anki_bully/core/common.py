"""Small shared types used across the core modules."""

from __future__ import annotations

from collections.abc import Callable
from enum import StrEnum

Clock = Callable[[], float]
"""Returns seconds from an arbitrary but monotonic origin."""


class ReviewPhase(StrEnum):
    WAITING = "waiting"
    """No card on screen: the session just started, or a card was just graded."""
    QUESTION = "question"
    ANSWER = "answer"


TIMED_PHASES = (ReviewPhase.QUESTION, ReviewPhase.ANSWER)
"""Phases whose durations feed the adaptive model."""
