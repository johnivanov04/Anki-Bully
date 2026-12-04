"""Break timer and tracker suspension: no detection, no punishment, no contamination."""

from __future__ import annotations

import pytest

from anki_bully.core.adaptive import ObservationOutcome
from anki_bully.core.breaks import BREAK_MINUTES, BreakTimer
from anki_bully.core.common import ReviewPhase
from anki_bully.core.distraction import DistractionKind
from anki_bully.core.session import EndReason
from tests.test_session_distraction import FIXED, GRACE, Env, fill_history

Q, A = ReviewPhase.QUESTION, ReviewPhase.ANSWER


# -- BreakTimer -------------------------------------------------------------------------------


def test_offered_break_lengths() -> None:
    assert BREAK_MINUTES == (1, 5, 10)


def test_break_runs_for_its_duration() -> None:
    timer = BreakTimer()
    assert not timer.active(0.0)
    assert timer.remaining(0.0) is None
    timer.start(100.0, 300.0)
    assert timer.active(100.0)
    assert timer.remaining(250.0) == 150.0
    assert timer.elapsed(250.0) == 150.0
    assert timer.active(399.9)
    assert not timer.active(400.0)
    assert timer.remaining(400.0) is None


def test_expiry_is_collected_exactly_once() -> None:
    timer = BreakTimer()
    timer.start(0.0, 60.0)
    assert not timer.collect_expired(59.0)
    assert timer.collect_expired(60.0)
    assert not timer.collect_expired(61.0)
    assert not timer.is_set()


def test_manual_end() -> None:
    timer = BreakTimer()
    assert not timer.end()
    timer.start(0.0, 600.0)
    assert timer.end()
    assert not timer.active(1.0)
    assert not timer.collect_expired(1000.0)


def test_starting_again_replaces_the_break() -> None:
    timer = BreakTimer()
    timer.start(0.0, 600.0)
    timer.start(10.0, 60.0)
    assert timer.remaining(10.0) == 60.0
    assert timer.elapsed(10.0) == 0.0


@pytest.mark.parametrize("bad", [0.0, -1.0, float("nan"), float("inf"), 3601.0])
def test_invalid_break_length_is_rejected(bad: float) -> None:
    with pytest.raises(ValueError, match="break length"):
        BreakTimer().start(0.0, bad)


# -- Tracker suspension ---------------------------------------------------------------------


@pytest.fixture
def env() -> Env:
    e = Env()
    e.tracker.start_session()
    return e


def test_no_distractions_are_detected_during_a_break(env: Env) -> None:
    env.new_card()
    env.tracker.suspend_detection()
    env.tracker.app_deactivated()
    env.wait(600)
    assert env.events == []
    assert env.tracker.check_inactivity() is None
    assert env.tracker.check_focus_loss() is None
    assert env.tracker.record_distraction(DistractionKind.INACTIVITY, 1, 1) is None


def test_inactivity_from_the_break_is_not_punished(env: Env) -> None:
    env.new_card()
    env.wait(50)  # 50 s idle before the break
    env.tracker.suspend_detection()
    env.wait(300)
    env.tracker.resume_detection(app_active=True)
    env.wait(int(FIXED) - 1)
    assert env.events == [], "a full threshold after the break before anything fires"
    env.wait(1)
    assert [(e.kind, e.elapsed_seconds) for e in env.events] == [
        (DistractionKind.INACTIVITY, FIXED)
    ]


def test_away_at_the_end_of_a_break_gets_a_full_grace_period(env: Env) -> None:
    env.new_card()
    env.tracker.suspend_detection()
    env.tracker.app_deactivated()  # ignored during the break
    env.wait(120)
    env.tracker.resume_detection(app_active=False)
    env.wait(int(GRACE) - 1)
    assert env.events == []
    env.wait(1)
    assert [e.kind for e in env.events] == [DistractionKind.FOCUS_LOSS]
    assert env.events[0].elapsed_seconds == GRACE
    assert env.events[0].new_incident


def test_returning_during_a_break_reports_nothing(env: Env) -> None:
    env.new_card()
    env.tracker.suspend_detection()
    env.tracker.app_deactivated()
    env.wait(30)
    assert env.tracker.app_activated() is None
    env.tracker.resume_detection(app_active=True)
    env.wait(10)
    assert env.events == []
    assert not env.tracker.is_away


def test_break_closes_an_open_incident(env: Env) -> None:
    env.new_card()
    env.wait(int(FIXED))
    assert env.tracker.incident_open
    env.tracker.suspend_detection()
    assert not env.tracker.incident_open
    env.tracker.resume_detection(app_active=True)
    env.wait(int(FIXED))
    assert [(e.incident_id, e.new_incident) for e in env.events] == [(1, True), (2, True)]


def test_phase_overlapping_a_break_is_not_learned(env: Env) -> None:
    card = env.new_card()
    env.wait(5)
    env.tracker.suspend_detection()
    env.wait(120)
    env.tracker.resume_detection(app_active=True)
    env.wait(3)
    env.tracker.answer_shown(card)
    result = env.tracker.last_observation
    assert result is not None
    assert result.outcome is ObservationOutcome.EXCLUDED_BREAK
    assert env.history.count(Q) == 0


def test_phases_entirely_inside_a_break_are_not_learned(env: Env) -> None:
    env.tracker.suspend_detection()
    for _ in range(3):
        env.review(think=4, decide=2)
    assert env.history.count(Q) == env.history.count(A) == 0
    assert env.tracker.reviews_completed == 3, "reviews during a break still count"


def test_phases_after_a_break_are_learned_normally(env: Env) -> None:
    env.tracker.suspend_detection()
    card = env.new_card()
    env.wait(30)
    env.tracker.resume_detection(app_active=True)
    env.tracker.answer_shown(card)  # question phase overlapped the break
    env.wait(4)
    env.tracker.card_graded(card)  # answer phase started after the break
    assert env.history.count(Q) == 0
    assert env.history.samples(A) == (4.0,)
    env.review(think=7, decide=3)
    assert env.history.samples(Q) == (7.0,)


def test_break_exclusion_wins_over_other_outcomes(env: Env) -> None:
    fill_history(env.history, Q, 10.0)  # adaptive threshold clamps to 25 s
    card = env.new_card()
    env.tracker.suspend_detection()
    env.wait(4000)  # longer than the 1-hour validity limit
    env.tracker.resume_detection(app_active=True)
    env.tracker.answer_shown(card)
    result = env.tracker.last_observation
    assert result is not None
    assert result.outcome is ObservationOutcome.EXCLUDED_BREAK
    assert env.history.count(Q) == 20


def test_session_started_during_a_break_is_suspended() -> None:
    env = Env()
    env.tracker.suspend_detection()
    env.tracker.start_session()
    env.review(think=4, decide=2)
    env.new_card()
    env.wait(300)
    assert env.events == []
    assert env.history.count(Q) == 0
    env.tracker.resume_detection(app_active=True)
    env.wait(int(FIXED))
    assert [e.kind for e in env.events] == [DistractionKind.INACTIVITY]


def test_suspension_outlives_sessions_until_resumed() -> None:
    env = Env()
    env.tracker.suspend_detection()
    env.tracker.start_session()
    env.tracker.end_session(EndReason.LEFT_REVIEW)
    assert env.tracker.detection_suspended
    env.tracker.resume_detection(app_active=True)
    assert not env.tracker.detection_suspended
    env.tracker.start_session()
    env.new_card()
    env.wait(int(FIXED))
    assert len(env.events) == 1


def test_suspend_and_resume_are_idempotent(env: Env) -> None:
    env.new_card()
    env.wait(10)
    env.tracker.resume_detection(app_active=True)  # not on a break: no reset
    env.wait(int(FIXED) - 10)
    assert len(env.events) == 1
    env.tracker.suspend_detection()
    env.tracker.suspend_detection()
    env.tracker.resume_detection(app_active=True)
    env.tracker.resume_detection(app_active=True)
    assert not env.tracker.detection_suspended


def test_long_break_is_not_mistaken_for_a_busy_anki(env: Env) -> None:
    """Resuming resets the poll clock, so the gap isn't absorbed as a busy period."""
    env.new_card()
    env.tracker.suspend_detection()
    env.clock.advance(300)  # no polls at all during the break
    env.tracker.resume_detection(app_active=True)
    env.wait(int(FIXED))
    assert len(env.events) == 1
    assert env.events[0].elapsed_seconds == FIXED
