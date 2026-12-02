"""Review session tracking and basic inactivity detection.

Pure Python with no Anki or Qt imports. Time comes from an injected
monotonic ``clock`` (``time.monotonic`` by default), so tests can drive time
explicitly instead of sleeping.

A *session* is one uninterrupted stretch in Anki's review screen. The
integration layer translates Anki hooks into calls on
:class:`ReviewSessionTracker` and asks it periodically whether the session
has gone idle.

Privacy: card IDs are only compared in memory to recognise duplicate or
repeated events. They never appear in any returned value, so they can't
leak into logs. No card content is ever seen.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

Clock = Callable[[], float]
"""Returns seconds from an arbitrary but monotonic origin."""


class ReviewPhase(StrEnum):
    WAITING = "waiting"
    """No card on screen: the session just started, or a card was just graded."""
    QUESTION = "question"
    ANSWER = "answer"


class EndReason(StrEnum):
    LEFT_REVIEW = "left_review"
    PROFILE_CLOSED = "profile_closed"
    RECONFIGURED = "reconfigured"


@dataclass(frozen=True)
class CardReview:
    """Timing for one graded card, measured from when its question appeared."""

    answer_revealed_after: float | None
    """Seconds until the answer was revealed, or ``None`` if never revealed."""
    graded_after: float
    """Seconds until the card was graded."""


@dataclass(frozen=True)
class InactivityEvent:
    session_id: int
    idle_seconds: float
    threshold_seconds: float
    phase: ReviewPhase


@dataclass(frozen=True)
class SessionSummary:
    session_id: int
    end_reason: EndReason
    duration_seconds: float
    card_reviews: tuple[CardReview, ...]
    inactivity_events: int

    @property
    def reviews_completed(self) -> int:
        return len(self.card_reviews)

    @property
    def average_seconds_per_card(self) -> float | None:
        if not self.card_reviews:
            return None
        return sum(r.graded_after for r in self.card_reviews) / len(self.card_reviews)


@dataclass
class _ActiveSession:
    session_id: int
    started_at: float
    last_activity_at: float
    phase: ReviewPhase = ReviewPhase.WAITING
    card_id: int | None = None
    card_shown_at: float = 0.0
    answer_shown_at: float | None = None
    card_reviews: list[CardReview] = field(default_factory=list)
    inactivity_events: int = 0
    inactivity_reported: bool = False


class ReviewSessionTracker:
    """Tracks at most one review session at a time.

    All methods are cheap and non-blocking. Events that don't fit the current
    state (no session, a different card, a repeat of an event already seen)
    are ignored and reported through the return value, so the integration
    layer never has to guard against Anki firing hooks twice.
    """

    def __init__(
        self,
        inactivity_threshold_seconds: float,
        clock: Clock = time.monotonic,
        *,
        first_session_id: int = 1,
    ) -> None:
        if inactivity_threshold_seconds <= 0:
            raise ValueError("inactivity_threshold_seconds must be positive")
        self._threshold = inactivity_threshold_seconds
        self._clock = clock
        self._session: _ActiveSession | None = None
        self._next_session_id = first_session_id

    # -- Read-only state ----------------------------------------------------

    @property
    def inactivity_threshold_seconds(self) -> float:
        return self._threshold

    @property
    def is_active(self) -> bool:
        return self._session is not None

    @property
    def next_session_id(self) -> int:
        """ID the next session will get; lets a replacement tracker continue numbering."""
        return self._next_session_id

    @property
    def session_id(self) -> int | None:
        return self._session.session_id if self._session else None

    @property
    def phase(self) -> ReviewPhase | None:
        return self._session.phase if self._session else None

    @property
    def reviews_completed(self) -> int:
        return len(self._session.card_reviews) if self._session else 0

    def session_elapsed_seconds(self) -> float | None:
        if self._session is None:
            return None
        return self._clock() - self._session.started_at

    def idle_seconds(self) -> float | None:
        if self._session is None:
            return None
        return self._clock() - self._session.last_activity_at

    # -- Session lifecycle --------------------------------------------------

    def start_session(self) -> int | None:
        """Start a session. Returns its ID, or ``None`` if one is already active."""
        if self._session is not None:
            return None
        now = self._clock()
        self._session = _ActiveSession(
            session_id=self._next_session_id, started_at=now, last_activity_at=now
        )
        self._next_session_id += 1
        return self._session.session_id

    def end_session(self, reason: EndReason) -> SessionSummary | None:
        """End the active session. Returns its summary, or ``None`` if none was active."""
        session = self._session
        if session is None:
            return None
        self._session = None
        return SessionSummary(
            session_id=session.session_id,
            end_reason=reason,
            duration_seconds=self._clock() - session.started_at,
            card_reviews=tuple(session.card_reviews),
            inactivity_events=session.inactivity_events,
        )

    # -- Review events --------------------------------------------------------

    def question_shown(self, card_id: int) -> bool:
        """Record a question being displayed. Returns ``False`` if ignored.

        Showing the question of the card already on screen again (Anki does
        this after the card is edited) keeps that card's timing. Any other card
        starts fresh timing; an ungraded previous card (buried, suspended,
        skipped) is dropped without counting as a review.
        """
        session = self._session
        if session is None:
            return False
        now = self._clock()
        same_card_redisplayed = session.card_id == card_id and session.phase in (
            ReviewPhase.QUESTION,
            ReviewPhase.ANSWER,
        )
        if not same_card_redisplayed:
            session.card_id = card_id
            session.card_shown_at = now
            session.answer_shown_at = None
        session.phase = ReviewPhase.QUESTION
        self._record_activity(session, now)
        return True

    def answer_shown(self, card_id: int) -> bool:
        """Record the answer being revealed. Returns ``False`` if ignored."""
        session = self._session
        if session is None or session.card_id != card_id or session.phase != ReviewPhase.QUESTION:
            return False
        now = self._clock()
        if session.answer_shown_at is None:
            session.answer_shown_at = now
        session.phase = ReviewPhase.ANSWER
        self._record_activity(session, now)
        return True

    def card_graded(self, card_id: int) -> CardReview | None:
        """Record the current card being graded. Returns ``None`` if ignored."""
        session = self._session
        if session is None or session.card_id != card_id or session.phase == ReviewPhase.WAITING:
            return None
        now = self._clock()
        review = CardReview(
            answer_revealed_after=(
                session.answer_shown_at - session.card_shown_at
                if session.answer_shown_at is not None
                else None
            ),
            graded_after=now - session.card_shown_at,
        )
        session.card_reviews.append(review)
        session.phase = ReviewPhase.WAITING
        self._record_activity(session, now)
        return review

    # -- Inactivity ---------------------------------------------------------

    def check_inactivity(self) -> InactivityEvent | None:
        """Report inactivity once per uninterrupted idle period.

        Returns an event the first time the session has been idle for at least
        the threshold. Later checks return ``None`` until review activity
        resets the idle period.
        """
        session = self._session
        if session is None or session.inactivity_reported:
            return None
        idle = self._clock() - session.last_activity_at
        if idle < self._threshold:
            return None
        session.inactivity_reported = True
        session.inactivity_events += 1
        return InactivityEvent(
            session_id=session.session_id,
            idle_seconds=idle,
            threshold_seconds=self._threshold,
            phase=session.phase,
        )

    @staticmethod
    def _record_activity(session: _ActiveSession, now: float) -> None:
        session.last_activity_at = now
        session.inactivity_reported = False


def describe_summary(summary: SessionSummary) -> str:
    """One-line, content-free description of a finished session for logs."""
    average = summary.average_seconds_per_card
    average_text = f", avg {average:.1f} s/card" if average is not None else ""
    return (
        f"Review session {summary.session_id} ended ({summary.end_reason}): "
        f"{summary.reviews_completed} review(s) in {_format_duration(summary.duration_seconds)}"
        f"{average_text}, {summary.inactivity_events} inactivity event(s)."
    )


def _format_duration(seconds: float) -> str:
    total = round(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"
