"""The session recorder follows the measurement contract in docs/ANALYTICS.md."""

from __future__ import annotations

from datetime import date

import pytest

from anki_bully.core.adaptive import ThresholdSource
from anki_bully.core.analytics import (
    MAX_OBSERVATION_GAP_SECONDS,
    MIN_SAVED_SECONDS,
    Category,
    DeliveryReport,
    Observation,
    RecapShown,
    ResponseOutcome,
    ReviewActivity,
    SessionRecord,
    SessionRecorder,
    SessionStatus,
)
from anki_bully.core.common import ReviewPhase
from anki_bully.core.distraction import DistractionEvent, DistractionKind

DAY = date(2026, 3, 10)
FOCUSED = Observation()
BREAK = Observation(on_break=True)
DIALOG = Observation(in_anki_dialog=True)
AWAY = Observation(distracted_by=(DistractionKind.FOCUS_LOSS,))
IDLE = Observation(distracted_by=(DistractionKind.INACTIVITY,))
BOTH = Observation(distracted_by=(DistractionKind.INACTIVITY, DistractionKind.FOCUS_LOSS))
FL, IA = DistractionKind.FOCUS_LOSS, DistractionKind.INACTIVITY


class Rec:
    """Drives a recorder like the controller does: an observation every second."""

    def __init__(self, start: Observation = FOCUSED) -> None:
        self.now = 0.0
        self.recorder = SessionRecorder(self.now, DAY, start)
        self.state = start
        self.session = 1

    def run(self, seconds: int, state: Observation | None = None) -> None:
        if state is not None:
            self.state = state
            self.recorder.observe(self.now, state)
        for _ in range(seconds):
            self.now += 1
            self.recorder.observe(self.now, self.state)

    def gap(self, seconds: float, then: Observation | None = None) -> None:
        """Anki didn't run the timer for a while."""
        self.now += seconds
        self.state = then or self.state
        self.recorder.observe(self.now, self.state)

    def event(self, kind: DistractionKind, incident: int, *, new: bool = True) -> None:
        self.recorder.distraction(
            DistractionEvent(
                kind=kind,
                session_id=self.session,
                incident_id=incident,
                new_incident=new,
                phase=ReviewPhase.QUESTION,
                detected_at=self.now,
                elapsed_seconds=60.0,
                threshold_seconds=60.0,
                threshold_source=ThresholdSource.FIXED,
            )
        )

    def deliver(
        self,
        incident: int,
        *,
        kind: DistractionKind = FL,
        reminder: bool = False,
        confirmed: bool = True,
        held: bool = False,
        anki_active: bool = True,
    ) -> None:
        self.recorder.delivery(
            self.now,
            DeliveryReport(self.session, incident, kind, reminder, confirmed, held, anki_active),
        )

    def act(self, activity: ReviewActivity) -> None:
        self.recorder.review_activity(self.now, activity)

    def finish(self) -> SessionRecord:
        return self.recorder.finish(self.now, "left_review")


def assert_reconciles(record: SessionRecord) -> None:
    assert sum(record.seconds.values()) == pytest.approx(record.total_seconds)
    assert all(v >= 0 for v in record.seconds.values())
    assert sum(record.distracted_by_kind.values()) == pytest.approx(
        record.time(Category.DISTRACTED)
    )
    assert record.eligible_seconds == pytest.approx(
        record.total_seconds
        - record.time(Category.BREAK)
        - record.time(Category.EXCLUDED)
        - record.time(Category.UNOBSERVABLE)
    )


# -- Time accounting ---------------------------------------------------------------------------


def test_every_second_goes_to_exactly_one_category() -> None:
    r = Rec()
    r.run(100)  # focused
    r.run(30, IDLE)  # inactivity detected
    r.run(20, FOCUSED)
    r.run(40, DIALOG)  # browsing in Anki
    r.run(60, BREAK)
    r.run(10, AWAY)
    r.run(5, FOCUSED)
    r.gap(10)  # Anki busy
    r.run(5)
    record = r.finish()
    assert record.total_seconds == 280
    assert record.seconds == {
        Category.FOCUSED: 130,
        Category.DISTRACTED: 40,
        Category.EXCLUDED: 40,
        Category.BREAK: 60,
        Category.UNOBSERVABLE: 10,
    }
    assert record.eligible_seconds == 170
    assert record.distracted_by_kind == {IA: 30, FL: 10}
    assert_reconciles(record)


def test_overlapping_episodes_are_counted_once_and_attributed_to_switching_away() -> None:
    r = Rec()
    r.run(10, AWAY)
    r.run(20, BOTH)  # also inactive while away
    r.run(5, IDLE)  # back in Anki, still not reviewing
    record = r.finish()
    assert record.time(Category.DISTRACTED) == 35, "union, not the sum of episodes"
    assert record.distracted_by_kind == {FL: 30, IA: 5}
    assert_reconciles(record)


def test_distraction_counts_from_detection_not_from_the_episode_start() -> None:
    """The threshold or grace period before detection is estimated focus."""
    r = Rec()
    r.run(59)  # idle but under the 60 s threshold: nothing detected yet
    r.run(30, IDLE)
    record = r.finish()
    assert record.time(Category.FOCUSED) == 59
    assert record.time(Category.DISTRACTED) == 30


def test_gaps_are_unobservable_unless_on_a_break_or_away() -> None:
    r = Rec()
    r.gap(MAX_OBSERVATION_GAP_SECONDS)  # exactly the limit: still observed
    r.gap(20)  # frozen UI while focused
    r.run(1, IDLE)
    r.gap(15)  # frozen UI while inactive: nothing known
    r.run(1, BREAK)
    r.gap(30)  # break time is known
    r.run(1, AWAY)
    r.gap(40)  # macOS throttles timers while Anki is in the background: time away is real
    record = r.finish()
    assert record.time(Category.UNOBSERVABLE) == 35
    assert record.time(Category.BREAK) == 31
    assert record.time(Category.DISTRACTED) == 1 + 1 + 40
    assert record.time(Category.FOCUSED) == MAX_OBSERVATION_GAP_SECONDS
    assert_reconciles(record)


def test_time_never_goes_backwards_and_repeated_observations_add_nothing() -> None:
    recorder = SessionRecorder(100.0, DAY, FOCUSED)
    for second in range(101, 111):
        recorder.observe(float(second), FOCUSED)
    recorder.observe(105.0, IDLE)  # a bogus earlier time adds nothing (state still updates)
    recorder.observe(110.0, IDLE)
    recorder.observe(float("nan"), IDLE)
    recorder.observe(111.0, IDLE)
    recorder.observe(112.0, FOCUSED)
    record = recorder.finish(112.0, "left_review")
    assert record.total_seconds == 12
    assert record.seconds == {Category.FOCUSED: 10, Category.DISTRACTED: 2}
    assert_reconciles(record)


def test_longest_focus_streak_is_broken_by_anything_but_focus() -> None:
    r = Rec()
    r.run(30)
    r.run(5, IDLE)
    r.run(50, FOCUSED)
    r.run(5, DIALOG)
    r.run(40, FOCUSED)
    r.run(1, BREAK)
    r.run(45, FOCUSED)
    r.gap(10)
    r.run(20)
    record = r.finish()
    assert record.longest_focus_seconds == 50


def test_zero_length_and_trivial_sessions_are_not_worth_saving() -> None:
    assert not SessionRecorder(5.0, DAY, FOCUSED).finish(5.0, "left_review").worth_saving
    short = Rec()
    short.run(int(MIN_SAVED_SECONDS) - 1)
    assert not short.finish().worth_saving
    graded = Rec()
    graded.run(2)
    graded.act(ReviewActivity.GRADE)
    assert graded.finish().worth_saving
    long_enough = Rec()
    long_enough.run(int(MIN_SAVED_SECONDS))
    assert long_enough.finish().worth_saving


def test_a_session_with_no_observations_is_unobservable() -> None:
    recorder = SessionRecorder(0.0, DAY, FOCUSED)
    record = recorder.finish(120.0, "profile_closed")
    assert record.seconds == {Category.UNOBSERVABLE: 120}
    assert record.eligible_seconds == 0


def test_snapshots_are_in_progress_and_finish_completes() -> None:
    r = Rec()
    r.run(30)
    snapshot = r.recorder.snapshot(r.now)
    assert snapshot.status is SessionStatus.IN_PROGRESS
    assert snapshot.end_reason is None
    assert snapshot.total_seconds == 30
    r.run(30)
    final = r.finish()
    assert final.status is SessionStatus.COMPLETE
    assert final.end_reason == "left_review"
    assert final.total_seconds == 60
    assert final.local_date == DAY


# -- Incidents, episodes, attempts ----------------------------------------------------------


def test_incidents_and_episodes_are_kept_apart() -> None:
    r = Rec()
    r.event(FL, 1)
    r.event(IA, 1, new=False)  # same incident, second detector
    r.act(ReviewActivity.GRADE)
    r.event(IA, 2)
    record = r.finish()
    assert record.incidents == 2
    assert record.episodes == {FL: 1, IA: 2}


def test_only_grades_count_as_review_attempts() -> None:
    r = Rec()
    for activity in (ReviewActivity.QUESTION, ReviewActivity.ANSWER, ReviewActivity.GRADE) * 3:
        r.act(activity)
    r.act(ReviewActivity.GRADE)  # the same card graded again (relearning) counts again
    assert r.finish().review_attempts == 4


def test_episodes_of_an_incident_that_began_before_the_record_are_ignored() -> None:
    """Analytics turned on mid-distraction: that incident isn't this record's."""
    r = Rec()
    r.event(IA, 4, new=False)
    assert r.finish().episodes == {}


# -- Interventions and responses ---------------------------------------------------------------


def test_resume_latency_is_measured_from_the_first_confirmed_message() -> None:
    r = Rec()
    r.event(IA, 1)
    r.run(3, IDLE)
    r.deliver(1, kind=IA)
    r.run(10)
    r.act(ReviewActivity.QUESTION)  # appears on its own: not a resumption
    r.run(2)
    r.act(ReviewActivity.ANSWER)
    record = r.finish()
    assert record.responses == (
        _response(IA, ResponseOutcome.RESUMED, resume=12.0, was_away=False),
    )


def test_reminders_never_create_extra_samples() -> None:
    r = Rec()
    r.event(FL, 1)
    r.deliver(1, anki_active=False)
    r.run(30, AWAY)
    r.deliver(1, reminder=True, anki_active=False)
    r.run(30, AWAY)
    r.deliver(1, reminder=True, anki_active=False)
    r.recorder.app_activated(r.now)
    r.run(5, FOCUSED)
    r.act(ReviewActivity.GRADE)
    record = r.finish()
    assert record.interventions == 3
    assert record.reminders == 2
    assert record.interventions_confirmed == 3
    assert record.responses == (
        _response(FL, ResponseOutcome.RESUMED, resume=65.0, returned=60.0, was_away=True),
    )


def test_returning_to_anki_is_not_resuming() -> None:
    r = Rec()
    r.event(FL, 1)
    r.deliver(1, anki_active=False)
    r.run(20, AWAY)
    r.recorder.app_activated(r.now)
    r.run(40, FOCUSED)
    record = r.finish()  # never reviewed again
    assert record.responses == (
        _response(FL, ResponseOutcome.SESSION_ENDED, returned=20.0, was_away=True),
    )


def test_a_new_distraction_supersedes_an_open_sample() -> None:
    r = Rec()
    r.event(FL, 1)
    r.deliver(1, anki_active=False)
    r.run(10, AWAY)
    r.recorder.app_activated(r.now)  # back, but doesn't review
    r.event(IA, 2)
    r.run(5, IDLE)
    r.deliver(2, kind=IA)
    r.run(7)
    r.act(ReviewActivity.GRADE)  # resolves only the newest sample
    record = r.finish()
    assert record.responses == (
        _response(FL, ResponseOutcome.SUPERSEDED, returned=10.0, was_away=True),
        _response(IA, ResponseOutcome.RESUMED, resume=7.0, was_away=False),
    )


def test_a_break_ends_a_sample_without_a_resume_time() -> None:
    r = Rec()
    r.event(IA, 1)
    r.deliver(1, kind=IA)
    r.run(5)
    r.recorder.break_started()
    r.run(60, BREAK)
    r.act(ReviewActivity.GRADE)
    record = r.finish()
    assert record.responses == (_response(IA, ResponseOutcome.BREAK, was_away=False),)


def test_unconfirmed_messages_count_as_attempts_but_start_no_sample() -> None:
    r = Rec()
    r.event(FL, 1)
    r.deliver(1, confirmed=False, held=True, anki_active=False)
    r.recorder.recap_shown(RecapShown(1, first_confirmation=True))  # shown on return
    r.event(FL, 2)
    r.deliver(2, confirmed=True, held=True, anki_active=False)  # spoken, and held
    r.recorder.recap_shown(RecapShown(1, first_confirmation=False))
    record = r.finish()
    assert record.interventions == 2
    assert record.interventions_confirmed == 2, "each delivered message counts once"
    assert [s.outcome for s in record.responses] == [ResponseOutcome.SESSION_ENDED]


def test_messages_for_unknown_incidents_count_but_start_no_sample() -> None:
    r = Rec()
    r.deliver(9)
    record = r.finish()
    assert record.interventions == 1
    assert record.responses == ()


# -- Configuration restarts --------------------------------------------------------------------


def test_a_configuration_restart_doesnt_add_an_incident_or_episode() -> None:
    r = Rec()
    r.event(FL, 1)
    r.deliver(1, anki_active=False)
    r.run(20, AWAY)
    r.recorder.suspend_for_restart(r.now)
    r.session = 2  # the tracker restarted
    r.recorder.resume_after_restart(r.now, FOCUSED)  # away, but within the new grace period
    r.run(5)
    r.event(FL, 1)  # the same absence, detected again
    r.run(10, AWAY)
    r.deliver(1, anki_active=False)  # the new tracker session's first message for it
    r.recorder.app_activated(r.now)
    r.act(ReviewActivity.GRADE)
    record = r.finish()
    assert record.incidents == 1
    assert record.episodes == {FL: 1}
    assert record.interventions == 2
    assert len(record.responses) == 1
    assert record.responses[0].resume_seconds == 35.0
    assert record.total_seconds == 35
    assert_reconciles(record)


def test_after_a_restart_a_new_distraction_still_counts() -> None:
    r = Rec()
    r.event(IA, 1)
    r.run(5, IDLE)
    r.recorder.suspend_for_restart(r.now)
    r.session = 2
    r.recorder.resume_after_restart(r.now, FOCUSED)
    r.act(ReviewActivity.GRADE)  # resolved: the next one is new
    r.event(IA, 1)
    assert r.finish().incidents == 2


def test_a_restart_while_focused_carries_nothing() -> None:
    r = Rec()
    r.event(IA, 1)
    r.act(ReviewActivity.GRADE)
    r.recorder.suspend_for_restart(r.now)
    r.session = 2
    r.recorder.resume_after_restart(r.now, FOCUSED)
    r.event(FL, 1)
    assert r.finish().incidents == 2


def _response(
    kind: DistractionKind,
    outcome: ResponseOutcome,
    *,
    resume: float | None = None,
    returned: float | None = None,
    was_away: bool,
) -> object:
    from anki_bully.core.analytics import ResponseRecord

    return ResponseRecord(kind, outcome, was_away, resume, returned)


# -- Phone companion metrics (Phase 6C) ------------------------------------------------------

PH = DistractionKind.PHONE
WATCHED = Observation(phone_monitored=True)
ON_PHONE = Observation(distracted_by=(PH,), phone_monitored=True)
PHONE_AND_AWAY = Observation(distracted_by=(FL, PH), phone_monitored=True)


def test_phone_time_is_counted_once_and_attributed_to_the_phone() -> None:
    rec = Rec(WATCHED)
    rec.run(10)
    rec.run(20, ON_PHONE)
    rec.run(5, PHONE_AND_AWAY)  # also away from Anki: still one distracted interval
    rec.run(5, WATCHED)
    record = rec.finish()
    assert_reconciles(record)
    assert record.time(Category.DISTRACTED) == 25
    assert record.distracted_by_kind[PH] == 25
    assert record.distracted_by_kind.get(FL, 0) == 0
    assert record.phone_monitored_seconds == 40


def test_monitored_time_excludes_breaks_and_unknown_monitoring() -> None:
    rec = Rec(WATCHED)
    rec.run(10)
    rec.run(10, Observation(on_break=True, phone_monitored=True))
    rec.run(10, FOCUSED)  # the phone can't tell (unavailable): not monitored
    record = rec.finish()
    assert record.phone_monitored_seconds == 10


def test_usage_thresholds_are_counts_and_nudges_arent_interventions() -> None:
    rec = Rec()
    rec.run(5)
    rec.recorder.phone_usage(10)
    rec.recorder.phone_usage(60)
    rec.recorder.delivery(rec.now, DeliveryReport(1, 0, PH, False, True, False, True, nudge=True))
    rec.run(5)
    record = rec.finish()
    assert record.phone_thresholds == 2
    assert record.phone_max_used_seconds == 60
    assert record.phone_nudges == 1
    assert record.interventions == 0
    assert record.time(Category.DISTRACTED) == 0  # thresholds have no duration
