"""Unit tests for the pure-Python review session tracker."""

from __future__ import annotations

import pytest

from anki_bully.core.adaptive import ThresholdSource
from anki_bully.core.distraction import DistractionKind
from anki_bully.core.session import (
    CardReview,
    EndReason,
    ReviewPhase,
    ReviewSessionTracker,
    SessionSummary,
    describe_summary,
)
from tests.fakes import FakeClock

THRESHOLD = 60.0


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def tracker(clock: FakeClock) -> ReviewSessionTracker:
    return ReviewSessionTracker(THRESHOLD, clock)


@pytest.fixture
def active(tracker: ReviewSessionTracker) -> ReviewSessionTracker:
    tracker.start_session()
    return tracker


def review_card(
    tracker: ReviewSessionTracker, clock: FakeClock, card_id: int, think: float, decide: float
) -> CardReview | None:
    tracker.question_shown(card_id)
    clock.advance(think)
    tracker.answer_shown(card_id)
    clock.advance(decide)
    return tracker.card_graded(card_id)


# -- Construction and session lifecycle ----------------------------------------


@pytest.mark.parametrize("bad", [0, -1, -0.5])
def test_threshold_must_be_positive(bad: float) -> None:
    with pytest.raises(ValueError, match="positive"):
        ReviewSessionTracker(bad)


def test_new_tracker_is_inactive(tracker: ReviewSessionTracker) -> None:
    assert not tracker.is_active
    assert tracker.session_id is None
    assert tracker.phase is None
    assert tracker.reviews_completed == 0
    assert tracker.idle_seconds() is None
    assert tracker.session_elapsed_seconds() is None
    assert tracker.check_inactivity() is None


def test_start_session_is_idempotent(tracker: ReviewSessionTracker) -> None:
    assert tracker.start_session() == 1
    assert tracker.start_session() is None
    assert tracker.session_id == 1
    assert tracker.phase is ReviewPhase.WAITING


def test_session_ids_increase_across_sessions(tracker: ReviewSessionTracker) -> None:
    assert tracker.start_session() == 1
    tracker.end_session(EndReason.LEFT_REVIEW)
    assert tracker.start_session() == 2


def test_end_session_without_session_returns_none(tracker: ReviewSessionTracker) -> None:
    assert tracker.end_session(EndReason.LEFT_REVIEW) is None


def test_end_session_twice_only_summarises_once(active: ReviewSessionTracker) -> None:
    assert active.end_session(EndReason.LEFT_REVIEW) is not None
    assert active.end_session(EndReason.PROFILE_CLOSED) is None
    assert not active.is_active


def test_session_elapsed(active: ReviewSessionTracker, clock: FakeClock) -> None:
    clock.advance(42)
    assert active.session_elapsed_seconds() == 42


# -- Normal review flow -------------------------------------------------------


def test_normal_session_tracks_per_card_timing(
    active: ReviewSessionTracker, clock: FakeClock
) -> None:
    first = review_card(active, clock, card_id=11, think=4, decide=2)
    second = review_card(active, clock, card_id=22, think=10, decide=1)
    clock.advance(3)  # between cards, then leave

    assert first == CardReview(answer_revealed_after=4, graded_after=6)
    assert second == CardReview(answer_revealed_after=10, graded_after=11)
    assert active.reviews_completed == 2

    summary = active.end_session(EndReason.LEFT_REVIEW)
    assert summary == SessionSummary(
        session_id=1,
        end_reason=EndReason.LEFT_REVIEW,
        duration_seconds=20,
        card_reviews=(first, second),
    )
    assert summary.reviews_completed == 2
    assert summary.average_seconds_per_card == pytest.approx(8.5)


def test_phases_follow_review_flow(active: ReviewSessionTracker) -> None:
    phases = [active.phase]
    active.question_shown(1)
    phases.append(active.phase)
    active.answer_shown(1)
    phases.append(active.phase)
    active.card_graded(1)
    phases.append(active.phase)
    assert phases == [
        ReviewPhase.WAITING,
        ReviewPhase.QUESTION,
        ReviewPhase.ANSWER,
        ReviewPhase.WAITING,
    ]


def test_empty_session_summary(active: ReviewSessionTracker) -> None:
    summary = active.end_session(EndReason.LEFT_REVIEW)
    assert summary is not None
    assert summary.reviews_completed == 0
    assert summary.average_seconds_per_card is None


def test_grade_without_answer_reveal_is_recorded(
    active: ReviewSessionTracker, clock: FakeClock
) -> None:
    active.question_shown(1)
    clock.advance(5)
    assert active.card_graded(1) == CardReview(answer_revealed_after=None, graded_after=5)


# -- Ignored, duplicate and out-of-order events --------------------------------


def test_events_without_session_are_ignored(tracker: ReviewSessionTracker) -> None:
    assert tracker.question_shown(1) is False
    assert tracker.answer_shown(1) is False
    assert tracker.card_graded(1) is None
    assert not tracker.is_active


def test_duplicate_answer_reveal_is_ignored(active: ReviewSessionTracker, clock: FakeClock) -> None:
    active.question_shown(1)
    clock.advance(3)
    assert active.answer_shown(1) is True
    clock.advance(4)
    assert active.answer_shown(1) is False
    clock.advance(1)
    review = active.card_graded(1)
    assert review == CardReview(answer_revealed_after=3, graded_after=8)


def test_duplicate_grade_is_ignored(active: ReviewSessionTracker) -> None:
    active.question_shown(1)
    active.answer_shown(1)
    assert active.card_graded(1) is not None
    assert active.card_graded(1) is None
    assert active.reviews_completed == 1


def test_events_for_other_cards_are_ignored(active: ReviewSessionTracker) -> None:
    active.question_shown(1)
    assert active.answer_shown(2) is False
    assert active.card_graded(2) is None
    assert active.phase is ReviewPhase.QUESTION
    assert active.reviews_completed == 0


def test_answer_before_any_question_is_ignored(active: ReviewSessionTracker) -> None:
    assert active.answer_shown(1) is False
    assert active.card_graded(1) is None


def test_same_card_redisplayed_keeps_timing(active: ReviewSessionTracker, clock: FakeClock) -> None:
    """Anki re-shows the current question after the card is edited."""
    active.question_shown(1)
    clock.advance(5)
    active.answer_shown(1)
    clock.advance(5)
    assert active.question_shown(1) is True  # redisplay
    assert active.phase is ReviewPhase.QUESTION
    clock.advance(2)
    active.answer_shown(1)
    clock.advance(1)
    review = active.card_graded(1)
    assert review == CardReview(answer_revealed_after=5, graded_after=13)


def test_skipped_card_is_not_counted(active: ReviewSessionTracker, clock: FakeClock) -> None:
    """A new question without a grade (bury/suspend) drops the old card."""
    active.question_shown(1)
    clock.advance(30)
    active.question_shown(2)
    clock.advance(4)
    active.answer_shown(2)
    review = active.card_graded(2)
    assert review == CardReview(answer_revealed_after=4, graded_after=4)
    assert active.reviews_completed == 1


def test_graded_card_shown_again_starts_fresh_timing(
    active: ReviewSessionTracker, clock: FakeClock
) -> None:
    """E.g. after undo: the same card is a new display, not a redisplay."""
    review_card(active, clock, card_id=1, think=2, decide=2)
    active.question_shown(1)
    clock.advance(7)
    review = active.card_graded(1)
    assert review == CardReview(answer_revealed_after=None, graded_after=7)
    assert active.reviews_completed == 2


# -- Inactivity detection -----------------------------------------------------


def test_no_inactivity_below_threshold(active: ReviewSessionTracker, clock: FakeClock) -> None:
    active.question_shown(1)
    clock.advance(THRESHOLD - 0.001)
    assert active.check_inactivity() is None


def test_inactivity_at_exact_threshold(active: ReviewSessionTracker, clock: FakeClock) -> None:
    active.question_shown(1)
    clock.advance(THRESHOLD)
    event = active.check_inactivity()
    assert event is not None
    assert event.kind is DistractionKind.INACTIVITY
    assert event.session_id == 1
    assert event.elapsed_seconds == THRESHOLD
    assert event.threshold_seconds == THRESHOLD
    assert event.threshold_source is ThresholdSource.FIXED
    assert event.phase is ReviewPhase.QUESTION
    assert event.incident_id == 1
    assert event.new_incident


def test_inactivity_reported_once_per_idle_period(
    active: ReviewSessionTracker, clock: FakeClock
) -> None:
    active.question_shown(1)
    clock.advance(THRESHOLD + 1)
    assert active.check_inactivity() is not None
    for _ in range(10):
        clock.advance(THRESHOLD)
        assert active.check_inactivity() is None


def test_inactivity_reports_phase(active: ReviewSessionTracker, clock: FakeClock) -> None:
    active.question_shown(1)
    active.answer_shown(1)
    clock.advance(THRESHOLD)
    event = active.check_inactivity()
    assert event is not None
    assert event.phase is ReviewPhase.ANSWER


def test_session_start_counts_as_activity(active: ReviewSessionTracker, clock: FakeClock) -> None:
    clock.advance(THRESHOLD - 1)
    assert active.check_inactivity() is None
    clock.advance(1)
    event = active.check_inactivity()
    assert event is not None
    assert event.phase is ReviewPhase.WAITING


@pytest.mark.parametrize("activity", ["question", "answer", "grade"])
def test_activity_resets_idle_and_rearms(
    active: ReviewSessionTracker, clock: FakeClock, activity: str
) -> None:
    active.question_shown(1)
    if activity == "grade":
        active.answer_shown(1)
    clock.advance(THRESHOLD)
    assert active.check_inactivity() is not None

    if activity == "question":
        assert active.question_shown(2)
    elif activity == "answer":
        assert active.answer_shown(1)
    else:
        assert active.card_graded(1) is not None

    assert active.idle_seconds() == 0
    clock.advance(THRESHOLD - 1)
    assert active.check_inactivity() is None
    clock.advance(1)
    assert active.check_inactivity() is not None


def test_ignored_events_do_not_reset_idle(active: ReviewSessionTracker, clock: FakeClock) -> None:
    active.question_shown(1)
    active.answer_shown(1)
    clock.advance(THRESHOLD / 2)
    active.answer_shown(1)  # duplicate, ignored
    active.card_graded(99)  # wrong card, ignored
    clock.advance(THRESHOLD / 2)
    assert active.check_inactivity() is not None


def test_inactivity_events_counted_in_summary(
    active: ReviewSessionTracker, clock: FakeClock
) -> None:
    active.question_shown(1)
    clock.advance(THRESHOLD)
    active.check_inactivity()
    active.answer_shown(1)
    clock.advance(THRESHOLD)
    active.check_inactivity()
    active.check_inactivity()
    summary = active.end_session(EndReason.LEFT_REVIEW)
    assert summary is not None
    assert summary.inactivity_signals == 2
    assert summary.distraction_incidents == 2  # the reveal in between closed the first


def test_no_inactivity_after_session_ends(active: ReviewSessionTracker, clock: FakeClock) -> None:
    active.end_session(EndReason.LEFT_REVIEW)
    clock.advance(THRESHOLD * 10)
    assert active.check_inactivity() is None


def test_new_session_starts_with_fresh_inactivity_state(
    active: ReviewSessionTracker, clock: FakeClock
) -> None:
    clock.advance(THRESHOLD)
    assert active.check_inactivity() is not None
    active.end_session(EndReason.LEFT_REVIEW)
    active.start_session()
    assert active.check_inactivity() is None
    clock.advance(THRESHOLD)
    event = active.check_inactivity()
    assert event is not None
    assert event.session_id == 2


# -- Log description -----------------------------------------------------------


@pytest.mark.parametrize(
    ("duration", "expected"),
    [(0, "0s"), (59.4, "59s"), (61, "1m 01s"), (3725, "1h 02m 05s")],
)
def test_describe_summary_formats_duration(duration: float, expected: str) -> None:
    summary = SessionSummary(1, EndReason.LEFT_REVIEW, duration, ())
    assert f"in {expected}," in describe_summary(summary)


def test_describe_summary_contents() -> None:
    summary = SessionSummary(
        session_id=3,
        end_reason=EndReason.PROFILE_CLOSED,
        duration_seconds=90,
        card_reviews=(CardReview(2, 4), CardReview(None, 6)),
        distraction_incidents=1,
        inactivity_signals=1,
        focus_loss_signals=1,
        observations_recorded=3,
        observations_excluded=1,
    )
    assert describe_summary(summary) == (
        "Review session 3 ended (profile_closed): 2 review(s) in 1m 30s, "
        "avg 5.0 s/card, 1 distraction incident(s) (inactivity signals 1, "
        "focus-loss signals 1), timing observations 3 recorded / 1 excluded."
    )


def test_first_session_id_continues_numbering(clock: FakeClock) -> None:
    tracker = ReviewSessionTracker(THRESHOLD, clock, first_session_id=7)
    assert tracker.next_session_id == 7
    assert tracker.start_session() == 7
    assert tracker.next_session_id == 8
