"""Connects Anki's reviewer hooks to the core session tracker.

The controller's ``on_*`` methods are registered as ``aqt.gui_hooks``
callbacks by :mod:`anki_bully.integration.addon`. The controller itself
imports nothing from Anki: it receives the current main-window state and a
timer factory as callables, so tests can drive it with fakes.

Logging is content-free: session numbers, durations, counts and phases only.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Protocol

from ..core.session import EndReason, ReviewSessionTracker, describe_summary

INACTIVITY_CHECK_INTERVAL_MS = 1000
"""How often to check for inactivity. Each check is a few float comparisons."""

REVIEW_STATE = "review"
TRANSIENT_STATES = frozenset({"resetRequired"})
"""States Anki passes through without tearing down the reviewer."""


class CardLike(Protocol):
    """The only part of ``anki.cards.Card`` we touch: its opaque numeric ID."""

    @property
    def id(self) -> int: ...


class TimerHandle(Protocol):
    """The subset of ``QTimer`` the controller uses."""

    def stop(self) -> None: ...
    def deleteLater(self) -> None: ...  # noqa: N802 (Qt API name)


TimerFactory = Callable[[int, Callable[[], None]], TimerHandle]
"""Starts a repeating timer: ``(interval_ms, callback) -> handle``."""


class ReviewSessionController:
    def __init__(
        self,
        tracker: ReviewSessionTracker,
        *,
        current_state: Callable[[], str],
        start_timer: TimerFactory,
        logger: logging.Logger,
    ) -> None:
        self._tracker = tracker
        self._current_state = current_state
        self._start_timer = start_timer
        self._logger = logger
        self._timer: TimerHandle | None = None

    @property
    def tracker(self) -> ReviewSessionTracker:
        return self._tracker

    @property
    def timer_running(self) -> bool:
        return self._timer is not None

    # -- Lifecycle ----------------------------------------------------------

    def resume_if_reviewing(self) -> None:
        """Start a session right away if Anki is already in review mode.

        Used after (re)installation, e.g. when the config changes mid-review.
        """
        if self._current_state() == REVIEW_STATE:
            self._ensure_session()

    def shutdown(self, reason: EndReason) -> None:
        """End any active session and release the timer. Safe to call repeatedly."""
        self._end_session(reason)
        self._stop_timer()

    # -- gui_hooks callbacks ------------------------------------------------

    def on_state_did_change(self, new_state: str, old_state: str) -> None:
        if new_state == REVIEW_STATE:
            self._ensure_session()
        elif new_state not in TRANSIENT_STATES:
            self._end_session(EndReason.LEFT_REVIEW)

    def on_question_shown(self, card: CardLike) -> None:
        # Anki shows the first question while entering review, before
        # state_did_change fires, so a question may be what starts a session.
        if self._current_state() != REVIEW_STATE:
            self._logger.debug("Ignored question shown outside review mode.")
            return
        self._ensure_session()
        self._tracker.question_shown(card.id)

    def on_answer_shown(self, card: CardLike) -> None:
        if not self._tracker.answer_shown(card.id):
            self._logger.debug("Ignored duplicate or out-of-order answer reveal.")

    def on_answer_card(self, reviewer: object, card: CardLike, ease: int) -> None:
        review = self._tracker.card_graded(card.id)
        if review is None:
            self._logger.debug("Ignored duplicate or out-of-order grade.")
            return
        revealed = (
            f"{review.answer_revealed_after:.1f} s"
            if review.answer_revealed_after is not None
            else "never"
        )
        self._logger.debug(
            "Card graded after %.1f s (answer revealed: %s); %d review(s) this session.",
            review.graded_after,
            revealed,
            self._tracker.reviews_completed,
        )

    def on_reviewer_will_end(self) -> None:
        self._end_session(EndReason.LEFT_REVIEW)

    def on_profile_will_close(self) -> None:
        self.shutdown(EndReason.PROFILE_CLOSED)

    def on_timer_tick(self) -> None:
        if not self._tracker.is_active:
            self._stop_timer()
            return
        event = self._tracker.check_inactivity()
        if event is not None:
            self._logger.info(
                "Inactivity detected in review session %d: no review activity for %.1f s "
                "(threshold %g s, phase=%s).",
                event.session_id,
                event.idle_seconds,
                event.threshold_seconds,
                event.phase,
            )

    # -- Internals ----------------------------------------------------------

    def _ensure_session(self) -> None:
        session_id = self._tracker.start_session()
        if session_id is not None:
            self._logger.info(
                "Review session %d started (inactivity threshold %g s).",
                session_id,
                self._tracker.inactivity_threshold_seconds,
            )
        if self._timer is None:
            self._timer = self._start_timer(INACTIVITY_CHECK_INTERVAL_MS, self.on_timer_tick)

    def _end_session(self, reason: EndReason) -> None:
        summary = self._tracker.end_session(reason)
        if summary is not None:
            self._logger.info(describe_summary(summary))
        self._stop_timer()

    def _stop_timer(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            timer.stop()
            timer.deleteLater()
