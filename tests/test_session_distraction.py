"""Tracker-level tests for Phase 2: adaptive thresholds, focus loss, incidents, pauses."""

from __future__ import annotations

import pytest

from anki_bully.core.adaptive import (
    AdaptiveSettings,
    AdaptiveThresholds,
    ObservationOutcome,
    PhaseThreshold,
    ThresholdSource,
    TimingHistory,
)
from anki_bully.core.common import ReviewPhase
from anki_bully.core.distraction import DistractionEvent, DistractionKind, DistractionState
from anki_bully.core.session import EndReason, ReviewSessionTracker
from tests.fakes import FakeClock

FIXED = 60.0
GRACE = 5.0
Q, A = ReviewPhase.QUESTION, ReviewPhase.ANSWER


class Env:
    def __init__(self, *, adaptive_enabled: bool = True, report_focus_loss: bool = True) -> None:
        self.clock = FakeClock()
        self.history = TimingHistory()
        self.adaptive = AdaptiveThresholds(self.history, AdaptiveSettings(enabled=adaptive_enabled))
        self.tracker = self.make_tracker(report_focus_loss=report_focus_loss)
        self.events: list[DistractionEvent] = []
        self._card = 0

    def make_tracker(self, **kwargs: bool) -> ReviewSessionTracker:
        return ReviewSessionTracker(
            FIXED, self.clock, adaptive=self.adaptive, focus_grace_seconds=GRACE, **kwargs
        )

    def wait(self, seconds: int, *, in_anki_dialog: bool = False, audio: bool = False) -> None:
        """Advance time in 1 s steps, polling like the real timer."""
        for _ in range(seconds):
            self.clock.advance(1)
            self.events += self.tracker.poll(in_anki_dialog=in_anki_dialog, audio_playing=audio)

    def new_card(self) -> int:
        self._card += 1
        self.tracker.question_shown(self._card)
        return self._card

    def review(self, think: int, decide: int) -> int:
        card = self.new_card()
        self.wait(think)
        self.tracker.answer_shown(card)
        self.wait(decide)
        self.tracker.card_graded(card)
        return card

    def kinds(self) -> list[tuple[DistractionKind, int, bool]]:
        return [(e.kind, e.incident_id, e.new_incident) for e in self.events]


@pytest.fixture
def env() -> Env:
    e = Env()
    e.tracker.start_session()
    return e


def fill_history(history: TimingHistory, phase: ReviewPhase, value: float, n: int = 20) -> None:
    for _ in range(n):
        history.add(phase, value)


# -- Observations and exclusions ---------------------------------------------------------


def test_clean_review_records_both_phases(env: Env) -> None:
    env.review(think=7, decide=3)
    assert env.history.samples(Q) == (7.0,)
    assert env.history.samples(A) == (3.0,)
    summary = env.tracker.end_session(EndReason.LEFT_REVIEW)
    assert summary is not None
    assert summary.observations_recorded == 2
    assert summary.observations_excluded == 0


def test_no_observations_without_adaptive_model() -> None:
    clock = FakeClock()
    tracker = ReviewSessionTracker(FIXED, clock)
    tracker.start_session()
    tracker.question_shown(1)
    clock.advance(5)
    tracker.answer_shown(1)
    assert tracker.last_observation is None


def test_skipped_card_is_not_observed(env: Env) -> None:
    env.new_card()
    env.wait(30)
    env.review(think=4, decide=2)  # next card shown without grading the first
    assert env.history.samples(Q) == (4.0,)


def test_grade_from_question_side_is_not_observed(env: Env) -> None:
    card = env.new_card()
    env.wait(4)
    env.tracker.card_graded(card)
    assert env.history.count(Q) == env.history.count(A) == 0


def test_session_end_mid_phase_is_not_observed(env: Env) -> None:
    env.new_card()
    env.wait(4)
    env.tracker.end_session(EndReason.LEFT_REVIEW)
    assert env.history.count(Q) == 0


def test_double_question_when_entering_review_keeps_observation(env: Env) -> None:
    """Real Anki 26.9.4 fetches and shows the first card twice within milliseconds."""
    card = env.new_card()
    env.tracker.question_shown(card)
    locked = env.tracker.current_threshold
    env.wait(6)
    env.tracker.question_shown(card)  # a later refresh redraw
    assert env.tracker.current_threshold == locked
    env.wait(1)
    env.tracker.answer_shown(card)
    observation = env.tracker.last_observation
    assert observation is not None
    assert observation.outcome is ObservationOutcome.RECORDED
    assert observation.seconds == 7


def test_edit_in_dialog_then_redraw_excludes_phase(env: Env) -> None:
    card = env.new_card()
    env.wait(3)
    env.wait(20, in_anki_dialog=True)  # Edit window open
    env.tracker.question_shown(card)  # Anki redraws the edited card
    env.wait(3)
    env.tracker.answer_shown(card)
    observation = env.tracker.last_observation
    assert observation is not None
    assert observation.outcome is ObservationOutcome.EXCLUDED_INTERRUPTED


def test_question_reappearing_after_reveal_is_interrupted(env: Env) -> None:
    card = env.new_card()
    env.wait(3)
    env.tracker.answer_shown(card)
    env.wait(2)
    env.tracker.question_shown(card)  # back to the question side of the same card
    env.wait(4)
    env.tracker.answer_shown(card)
    observation = env.tracker.last_observation
    assert observation is not None
    assert observation.outcome is ObservationOutcome.EXCLUDED_INTERRUPTED


def test_inactivity_flagged_phase_recorded_capped(env: Env) -> None:
    card = env.new_card()
    env.wait(200)  # stared at the card for 200 s, never left Anki
    env.tracker.answer_shown(card)
    observation = env.tracker.last_observation
    assert observation is not None
    assert observation.outcome is ObservationOutcome.RECORDED_SLOW
    assert observation.seconds == 200
    assert observation.recorded_seconds == 2 * FIXED


# -- Locked, adaptive thresholds -----------------------------------------------------------


def test_cold_start_uses_fixed_then_switches_per_phase(env: Env) -> None:
    for _ in range(19):
        env.review(think=8, decide=2)
    env.new_card()
    assert env.tracker.current_threshold == PhaseThreshold(FIXED, ThresholdSource.FIXED)
    env.wait(8)
    env.tracker.answer_shown(env._card)
    env.wait(2)
    env.tracker.card_graded(env._card)  # 20th clean review
    env.new_card()
    assert env.tracker.current_threshold == PhaseThreshold(25.0, ThresholdSource.ADAPTIVE, 20)


def test_threshold_locked_for_the_whole_phase(env: Env) -> None:
    env.new_card()
    locked = env.tracker.current_threshold
    fill_history(env.history, Q, 100.0, n=50)  # history changes mid-phase
    env.wait(10)
    assert env.tracker.current_threshold == locked
    env.review(think=2, decide=1)
    current = env.tracker.current_threshold  # waiting phase: always fixed
    assert current is not None
    assert current.source is ThresholdSource.FIXED
    env.new_card()
    current = env.tracker.current_threshold
    assert current is not None
    assert current.source is ThresholdSource.ADAPTIVE


def test_adaptive_threshold_drives_inactivity(env: Env) -> None:
    fill_history(env.history, Q, 8.0)
    env.new_card()
    env.wait(24)
    assert env.events == []
    env.wait(1)
    assert len(env.events) == 1
    event = env.events[0]
    assert event.kind is DistractionKind.INACTIVITY
    assert event.threshold_seconds == 25.0
    assert event.threshold_source is ThresholdSource.ADAPTIVE


def test_answer_phase_uses_its_own_distribution(env: Env) -> None:
    fill_history(env.history, Q, 100.0)  # slow thinker
    fill_history(env.history, A, 2.0)  # quick grader
    card = env.new_card()
    q_threshold = env.tracker.current_threshold
    env.wait(30)
    env.tracker.answer_shown(card)
    a_threshold = env.tracker.current_threshold
    assert q_threshold == PhaseThreshold(100.0, ThresholdSource.ADAPTIVE, 20)
    assert a_threshold == PhaseThreshold(25.0, ThresholdSource.ADAPTIVE, 20)
    assert env.events == []


def test_fixed_mode_ignores_history_but_keeps_learning() -> None:
    e = Env(adaptive_enabled=False)
    fill_history(e.history, Q, 8.0)
    e.tracker.start_session()
    e.review(think=4, decide=2)
    e.new_card()
    assert e.tracker.current_threshold == PhaseThreshold(FIXED, ThresholdSource.FIXED)
    assert e.history.count(Q) == 21


def test_history_survives_across_sessions(env: Env) -> None:
    for _ in range(20):
        env.review(think=8, decide=2)
    env.tracker.end_session(EndReason.LEFT_REVIEW)
    env.tracker.start_session()
    env.new_card()
    current = env.tracker.current_threshold
    assert current is not None
    assert current.source is ThresholdSource.ADAPTIVE


# -- Legitimate pauses: Anki dialogs, audio, busy Anki ---------------------------------------


def test_anki_dialog_pauses_idle_and_excludes_phase(env: Env) -> None:
    card = env.new_card()
    env.wait(10)
    env.wait(300, in_anki_dialog=True)  # editing the card / browsing for 5 minutes
    assert env.events == []
    # Dialog state is sampled once per poll, so pauses start/end within 1 s.
    assert env.tracker.idle_seconds() == pytest.approx(10, abs=1)
    env.wait(48)
    assert env.events == []
    env.wait(2)  # about 60 s of non-dialog idle time in total
    assert [e.kind for e in env.events] == [DistractionKind.INACTIVITY]
    env.tracker.answer_shown(card)
    observation = env.tracker.last_observation
    assert observation is not None
    assert observation.outcome is ObservationOutcome.EXCLUDED_INTERRUPTED


def test_audio_pauses_idle_without_excluding_phase(env: Env) -> None:
    card = env.new_card()
    env.wait(90, audio=True)  # a long audio clip
    env.wait(5)
    assert env.events == []
    env.tracker.answer_shown(card)
    observation = env.tracker.last_observation
    assert observation is not None
    assert observation.outcome is ObservationOutcome.RECORDED
    assert observation.seconds == 5  # active time, audio excluded


def test_activity_during_audio_restarts_phase_accounting(env: Env) -> None:
    card = env.new_card()
    env.wait(10, audio=True)
    env.tracker.answer_shown(card)  # revealed while audio still playing
    env.wait(10, audio=True)
    env.wait(3)
    env.tracker.card_graded(card)
    observation = env.tracker.last_observation
    assert observation is not None
    assert observation.phase is A
    assert observation.seconds == pytest.approx(3, abs=1)  # pause ends at the next poll


def test_busy_anki_gap_is_not_idle_time(env: Env) -> None:
    card = env.new_card()
    env.wait(5)
    env.clock.advance(120)  # progress dialog: Anki skipped our ticks
    env.wait(1)
    assert env.events == []
    assert env.tracker.idle_seconds() == pytest.approx(6, abs=1)
    env.tracker.answer_shown(card)
    observation = env.tracker.last_observation
    assert observation is not None
    assert observation.outcome is ObservationOutcome.EXCLUDED_INTERRUPTED


def test_short_poll_jitter_is_not_a_gap(env: Env) -> None:
    card = env.new_card()
    env.clock.advance(2.5)
    env.tracker.poll()
    env.tracker.answer_shown(card)
    observation = env.tracker.last_observation
    assert observation is not None
    assert observation.outcome is ObservationOutcome.RECORDED


def test_gap_while_away_counts_as_away(env: Env) -> None:
    env.new_card()
    env.tracker.app_deactivated()
    env.clock.advance(120)  # macOS may throttle background timers
    events = env.tracker.poll()
    # The gap is not absorbed: time away is real, so both detectors report it.
    assert [e.kind for e in events] == [DistractionKind.FOCUS_LOSS, DistractionKind.INACTIVITY]
    assert env.tracker.idle_seconds() == 120


# -- Focus loss -------------------------------------------------------------------------


def test_focus_loss_grace_boundary(env: Env) -> None:
    env.new_card()
    env.tracker.app_deactivated()
    env.wait(4)
    assert env.events == []
    env.wait(1)
    assert env.kinds() == [(DistractionKind.FOCUS_LOSS, 1, True)]
    assert env.events[0].elapsed_seconds == GRACE
    assert env.events[0].threshold_seconds == GRACE


def test_one_focus_event_per_absence_and_rearm(env: Env) -> None:
    card = env.new_card()
    env.tracker.app_deactivated()
    env.wait(30)
    assert env.tracker.app_activated() == 30
    env.tracker.answer_shown(card)  # resumed reviewing
    env.tracker.app_deactivated()
    env.wait(5)
    focus = [e for e in env.events if e.kind is DistractionKind.FOCUS_LOSS]
    assert len(focus) == 2
    assert [e.incident_id for e in focus] == [1, 2]


def test_rapid_focus_transitions_are_ignored(env: Env) -> None:
    card = env.new_card()
    for _ in range(10):
        env.tracker.app_deactivated()
        env.wait(2)
        env.tracker.app_activated()
        env.wait(1)
    assert env.events == []
    env.tracker.answer_shown(card)
    observation = env.tracker.last_observation
    assert observation is not None
    # 20 s away in total during the phase: not a distraction event, but the timing is tainted.
    assert observation.outcome is ObservationOutcome.EXCLUDED_FOCUS_LOSS


def test_single_brief_absence_keeps_observation(env: Env) -> None:
    card = env.new_card()
    env.wait(3)
    env.tracker.app_deactivated()
    env.wait(2)
    env.tracker.app_activated()
    env.wait(3)
    env.tracker.answer_shown(card)
    observation = env.tracker.last_observation
    assert observation is not None
    assert observation.outcome is ObservationOutcome.RECORDED


def test_focus_loss_excludes_observation(env: Env) -> None:
    card = env.new_card()
    env.tracker.app_deactivated()
    env.wait(20)
    env.tracker.app_activated()
    env.tracker.answer_shown(card)
    observation = env.tracker.last_observation
    assert observation is not None
    assert observation.outcome is ObservationOutcome.EXCLUDED_FOCUS_LOSS


def test_disabled_focus_reporting_still_protects_history() -> None:
    e = Env(report_focus_loss=False)
    e.tracker.start_session()
    card = e.new_card()
    e.tracker.app_deactivated()
    e.wait(20)
    e.tracker.app_activated()
    e.tracker.answer_shown(card)
    assert e.events == []
    observation = e.tracker.last_observation
    assert observation is not None
    assert observation.outcome is ObservationOutcome.EXCLUDED_FOCUS_LOSS


def test_focus_events_ignored_outside_session() -> None:
    e = Env()
    e.tracker.app_deactivated()
    assert e.tracker.app_activated() is None
    assert e.tracker.poll() == []
    assert not e.tracker.is_away


def test_session_end_resets_focus_state(env: Env) -> None:
    env.tracker.app_deactivated()
    env.tracker.end_session(EndReason.LEFT_REVIEW)
    env.tracker.start_session()
    assert not env.tracker.is_away


# -- Overlapping detectors and incidents ---------------------------------------------------


def test_focus_loss_then_inactivity_is_one_incident(env: Env) -> None:
    env.new_card()
    env.tracker.app_deactivated()
    env.wait(90)
    assert env.kinds() == [
        (DistractionKind.FOCUS_LOSS, 1, True),
        (DistractionKind.INACTIVITY, 1, False),
    ]
    summary = env.tracker.end_session(EndReason.LEFT_REVIEW)
    assert summary is not None
    assert summary.distraction_incidents == 1
    assert summary.focus_loss_signals == 1
    assert summary.inactivity_signals == 1


def test_inactivity_then_focus_loss_is_one_incident(env: Env) -> None:
    env.new_card()
    env.wait(60)
    env.tracker.app_deactivated()
    env.wait(5)
    assert env.kinds() == [
        (DistractionKind.INACTIVITY, 1, True),
        (DistractionKind.FOCUS_LOSS, 1, False),
    ]


def test_returning_resolves_the_focus_loss_incident(env: Env) -> None:
    """Phase 3.1: leaving again after a return is a new incident, without grading."""
    env.new_card()
    env.tracker.app_deactivated()
    env.wait(10)
    env.tracker.app_activated()
    assert not env.tracker.incident_open
    env.wait(3)
    env.tracker.app_deactivated()  # left again before doing anything
    env.wait(10)
    assert env.kinds() == [
        (DistractionKind.FOCUS_LOSS, 1, True),
        (DistractionKind.FOCUS_LOSS, 2, True),
    ]


def test_brief_return_within_grace_does_not_resolve(env: Env) -> None:
    """Only a *reported* absence is resolved by coming back."""
    env.new_card()
    env.wait(int(FIXED))  # inactivity incident 1, in Anki
    env.tracker.app_deactivated()
    env.wait(2)
    env.tracker.app_activated()  # back before the grace period
    assert env.tracker.incident_open
    env.tracker.app_deactivated()
    env.wait(10)
    assert env.kinds() == [
        (DistractionKind.INACTIVITY, 1, True),
        (DistractionKind.FOCUS_LOSS, 1, False),
    ]


def test_return_starts_a_new_idle_period(env: Env) -> None:
    """Coming back is never punished at once; inactivity is then judged on its own."""
    env.new_card()
    env.tracker.app_deactivated()
    env.wait(100)  # focus loss, then inactivity, one incident
    env.tracker.app_activated()
    env.wait(int(FIXED) - 1)
    assert len(env.events) == 2
    env.wait(1)
    assert env.kinds()[-1] == (DistractionKind.INACTIVITY, 2, True)
    assert env.events[-1].elapsed_seconds == FIXED


def test_review_activity_closes_incident(env: Env) -> None:
    card = env.new_card()
    env.wait(60)
    assert env.tracker.incident_open
    env.tracker.answer_shown(card)
    assert not env.tracker.incident_open
    env.wait(60)
    assert [(e.incident_id, e.new_incident) for e in env.events] == [(1, True), (2, True)]


def test_activity_while_away_does_not_close_incident(env: Env) -> None:
    """E.g. Anki's auto-advance revealing the answer while the user is elsewhere."""
    card = env.new_card()
    env.tracker.app_deactivated()
    env.wait(6)
    env.tracker.answer_shown(card)
    assert env.tracker.incident_open
    env.wait(60)
    assert all(not e.new_incident for e in env.events[1:])


def test_external_signal_joins_open_incident(env: Env) -> None:
    env.new_card()
    env.wait(60)
    event = env.tracker.record_distraction(DistractionKind.FOCUS_LOSS, 12.0, 5.0)
    assert event is not None
    assert (event.incident_id, event.new_incident) == (1, False)


def test_external_signal_outside_session_is_dropped() -> None:
    assert Env().tracker.record_distraction(DistractionKind.FOCUS_LOSS, 1, 1) is None


def test_events_carry_no_card_identifiers(env: Env) -> None:
    env.new_card()
    env.tracker.app_deactivated()
    env.wait(70)
    for event in env.events:
        assert set(vars(event)) == {
            "kind",
            "session_id",
            "incident_id",
            "new_incident",
            "phase",
            "detected_at",
            "elapsed_seconds",
            "threshold_seconds",
            "threshold_source",
        }


# -- Distraction state snapshot (Phase 3.1) -------------------------------------------------


def test_state_is_none_outside_a_session_and_on_a_break() -> None:
    e = Env()
    assert e.tracker.distraction_state() is None
    e.tracker.start_session()
    assert e.tracker.distraction_state() == DistractionState(1, None, ())
    e.tracker.suspend_detection()
    assert e.tracker.distraction_state() is None


def test_state_lists_active_episodes(env: Env) -> None:
    env.new_card()
    env.wait(int(FIXED))
    assert env.tracker.distraction_state() == DistractionState(1, 1, (DistractionKind.INACTIVITY,))
    env.tracker.app_deactivated()
    env.wait(int(GRACE))
    assert env.tracker.distraction_state() == DistractionState(
        1, 1, (DistractionKind.FOCUS_LOSS, DistractionKind.INACTIVITY)
    )
    env.tracker.app_activated()
    assert env.tracker.distraction_state() == DistractionState(1, None, ())


def test_focus_loss_is_not_active_before_the_grace_period(env: Env) -> None:
    env.new_card()
    env.tracker.app_deactivated()
    env.wait(int(GRACE) - 1)
    assert env.tracker.distraction_state() == DistractionState(1, None, ())


def test_paused_inactivity_is_not_active(env: Env) -> None:
    env.new_card()
    env.wait(int(FIXED))
    env.wait(3, in_anki_dialog=True)
    state = env.tracker.distraction_state()
    assert state is not None
    assert state.incident_id == 1
    assert state.active == ()
    assert not state.distracted


def test_unreported_focus_loss_detection_has_no_episode() -> None:
    e = Env(report_focus_loss=False)
    e.tracker.start_session()
    e.new_card()
    e.tracker.app_deactivated()
    e.wait(30)
    state = e.tracker.distraction_state()
    assert state is not None
    assert DistractionKind.FOCUS_LOSS not in state.active


def test_external_kinds_stay_active_until_the_incident_closes(env: Env) -> None:
    card = env.new_card()
    watch: DistractionKind = "watch"  # type: ignore[assignment]  # a kind without its own end
    env.tracker.record_distraction(watch, 1.0, 1.0)
    state = env.tracker.distraction_state()
    assert state is not None
    assert state.active == (watch,)
    env.tracker.answer_shown(card)
    assert env.tracker.distraction_state() == DistractionState(1, None, ())


# -- Phone companion episodes (Phase 6C) ------------------------------------------------------

PHONE = DistractionKind.PHONE


def test_a_phone_episode_keeps_the_incident_open_through_review_activity(env: Env) -> None:
    card = env.new_card()
    env.wait(2)
    event = env.tracker.record_distraction(PHONE, 1.0, 0.0)
    assert event is not None
    assert event.new_incident
    env.tracker.answer_shown(card)  # the user may grade while scrolling the phone
    state = env.tracker.distraction_state()
    assert state is not None
    assert state.incident_id == 1
    assert state.active == (PHONE,)
    assert env.tracker.end_distraction(PHONE)
    assert env.tracker.distraction_state() == DistractionState(1, None, ())


def test_ending_the_phone_episode_keeps_a_desktop_episode_open(env: Env) -> None:
    env.new_card()
    env.tracker.app_deactivated()
    env.wait(6)  # focus loss detected after the grace period
    env.tracker.record_distraction(PHONE, 0.0, 0.0)
    state = env.tracker.distraction_state()
    assert state is not None
    assert set(state.active) == {DistractionKind.FOCUS_LOSS, PHONE}
    assert state.incident_id == 1  # one incident for both
    assert env.tracker.end_distraction(PHONE)
    state = env.tracker.distraction_state()
    assert state is not None
    assert state.incident_id == 1
    assert state.active == (DistractionKind.FOCUS_LOSS,)


def test_returning_to_anki_doesnt_end_a_phone_episode(env: Env) -> None:
    env.new_card()
    env.tracker.record_distraction(PHONE, 0.0, 0.0)
    env.tracker.app_deactivated()
    env.wait(6)  # focus loss joins the phone's incident
    env.tracker.app_activated()
    state = env.tracker.distraction_state()
    assert state is not None
    assert state.incident_id == 1  # the phone still reports a picked app
    assert state.active == (PHONE,)
    assert env.tracker.end_distraction(PHONE)  # only the phone ends it
    assert env.tracker.distraction_state() == DistractionState(1, None, ())


def test_ending_an_episode_that_isnt_active_does_nothing(env: Env) -> None:
    assert not env.tracker.end_distraction(PHONE)  # no session
    env.new_card()
    assert not env.tracker.end_distraction(PHONE)
    assert not env.tracker.external_active(PHONE)


def test_no_phone_episode_during_a_break(env: Env) -> None:
    env.new_card()
    env.tracker.suspend_detection()
    assert env.tracker.record_distraction(PHONE, 1.0, 0.0) is None
    assert not env.tracker.external_active(PHONE)
