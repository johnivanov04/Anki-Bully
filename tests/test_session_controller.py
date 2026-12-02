"""Tests for the hook-facing controller, using fake timers and a fake clock."""

from __future__ import annotations

import logging

import pytest

from anki_bully.core.adaptive import AdaptiveThresholds, TimingHistory
from anki_bully.core.common import ReviewPhase
from anki_bully.core.distraction import DistractionEvent, DistractionKind
from anki_bully.core.session import EndReason, ReviewSessionTracker
from anki_bully.integration.session_controller import (
    INACTIVITY_CHECK_INTERVAL_MS,
    ReviewSessionController,
)
from tests.fakes import FakeCard, FakeClock, FakeTimerFactory

THRESHOLD = 60.0
CARD = FakeCard(id=1_700_000_000_123)  # distinctive, to prove it never reaches the log


class Harness:
    def __init__(self, *, adaptive: bool = False) -> None:
        self.clock = FakeClock()
        self.timers = FakeTimerFactory()
        self.state = "deckBrowser"
        self.app_active = True
        self.in_dialog = False
        self.audio = False
        self.received: list[DistractionEvent] = []
        self.history = TimingHistory()
        self.tracker = ReviewSessionTracker(
            THRESHOLD,
            self.clock,
            adaptive=AdaptiveThresholds(self.history) if adaptive else None,
        )
        self.controller = ReviewSessionController(
            self.tracker,
            current_state=lambda: self.state,
            start_timer=self.timers,
            logger=logging.getLogger("test.controller"),
            is_app_active=lambda: self.app_active,
            in_anki_dialog=lambda: self.in_dialog,
            audio_playing=lambda: self.audio,
            distraction_listeners=[self.received.append],
        )

    def switch_away(self) -> None:
        self.app_active = False
        self.controller.on_app_state_changed("inactive")

    def come_back(self) -> None:
        self.app_active = True
        self.controller.on_app_state_changed("active")

    def enter_review(self, card: FakeCard | None = CARD) -> None:
        old, self.state = self.state, "review"
        if card is not None:
            self.controller.on_question_shown(card)
        self.controller.on_state_did_change("review", old)

    def leave_review(self, new_state: str = "overview") -> None:
        old = self.state
        if old == "review" and new_state not in ("review", "resetRequired"):
            self.controller.on_reviewer_will_end()
        self.state = new_state
        self.controller.on_state_did_change(new_state, old)

    def review(self, card: FakeCard, seconds: float = 2) -> None:
        self.controller.on_question_shown(card)
        self.clock.advance(seconds / 2)
        self.controller.on_answer_shown(card)
        self.clock.advance(seconds / 2)
        self.controller.on_answer_card(object(), card, 3)

    def idle(self, seconds: float) -> None:
        """Advance time one timer tick at a time, like the real QTimer."""
        for _ in range(int(seconds)):
            self.clock.advance(1)
            self.timers.tick()


@pytest.fixture
def h(caplog: pytest.LogCaptureFixture) -> Harness:
    caplog.set_level(logging.DEBUG, logger="test.controller")
    return Harness()


def inactivity_logs(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [r.getMessage() for r in caplog.records if "inactivity: no review" in r.getMessage()]


# -- Session start ----------------------------------------------------------------


def test_first_question_starts_session_and_timer(h: Harness) -> None:
    h.enter_review()
    assert h.tracker.session_id == 1
    assert len(h.timers.timers) == 1
    assert h.timers.timers[0].interval_ms == INACTIVITY_CHECK_INTERVAL_MS


def test_state_change_alone_starts_session(h: Harness) -> None:
    h.enter_review(card=None)
    assert h.tracker.is_active
    assert len(h.timers.running) == 1


def test_question_then_state_change_creates_one_session_and_timer(
    h: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    h.enter_review()
    h.controller.on_state_did_change("review", "review")  # Anki re-enters review
    assert h.tracker.session_id == 1
    assert len(h.timers.timers) == 1
    assert caplog.text.count("Review session 1 started") == 1


def test_question_outside_review_is_ignored(h: Harness) -> None:
    h.controller.on_question_shown(CARD)
    assert not h.tracker.is_active
    assert h.timers.timers == []


def test_resume_if_reviewing(h: Harness) -> None:
    h.controller.resume_if_reviewing()
    assert not h.tracker.is_active
    h.state = "review"
    h.controller.resume_if_reviewing()
    assert h.tracker.is_active
    assert len(h.timers.running) == 1


# -- Normal flow and duplicates ----------------------------------------------------


def test_normal_session_counts_reviews(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    h.enter_review()
    h.clock.advance(1)
    h.controller.on_answer_shown(CARD)
    h.clock.advance(1)
    h.controller.on_answer_card(object(), CARD, 3)
    for card_id in (2, 3):
        h.review(FakeCard(card_id))
    h.leave_review()
    assert "Review session 1 ended (left_review): 3 review(s) in 6s" in caplog.text
    assert "avg 2.0 s/card" in caplog.text


def test_duplicate_events_are_ignored(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    h.enter_review()
    h.controller.on_answer_shown(CARD)
    h.controller.on_answer_shown(CARD)
    h.controller.on_answer_card(object(), CARD, 3)
    h.controller.on_answer_card(object(), CARD, 3)
    assert h.tracker.reviews_completed == 1
    assert "Ignored duplicate or out-of-order answer reveal." in caplog.text
    assert "Ignored duplicate or out-of-order grade." in caplog.text


def test_logs_contain_no_card_ids(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    h.enter_review()
    h.review(CARD)
    h.idle(THRESHOLD)
    h.leave_review()
    assert caplog.records, "expected some logging"
    assert str(CARD.id) not in caplog.text


# -- Session end and lifecycle transitions -----------------------------------------


def test_leaving_review_ends_session_and_releases_timer(
    h: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    h.enter_review()
    timer = h.timers.timers[0]
    h.leave_review("deckBrowser")
    assert not h.tracker.is_active
    assert timer.stopped
    assert timer.deleted
    assert not h.controller.timer_running
    # reviewer_will_end and state_did_change both fired; summary logged once.
    assert caplog.text.count("Review session 1 ended") == 1


def test_reset_required_does_not_end_session(h: Harness) -> None:
    h.enter_review()
    h.leave_review("resetRequired")
    assert h.tracker.session_id == 1
    h.enter_review()
    assert h.tracker.session_id == 1
    assert len(h.timers.timers) == 1


def test_switching_decks_starts_a_new_session(h: Harness) -> None:
    h.enter_review()
    h.review(CARD)
    h.leave_review("overview")  # e.g. deck finished, or user picks another deck
    h.leave_review("deckBrowser")
    h.enter_review(FakeCard(2))
    assert h.tracker.session_id == 2
    assert h.tracker.reviews_completed == 0
    assert [t.stopped for t in h.timers.timers] == [True, False]


def test_profile_close_ends_session_and_timer(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    h.enter_review()
    h.controller.on_profile_will_close()
    h.leave_review("profileManager")
    assert not h.tracker.is_active
    assert h.timers.running == []
    assert "ended (profile_closed)" in caplog.text
    assert caplog.text.count("Review session 1 ended") == 1


def test_profile_close_outside_review_is_harmless(h: Harness) -> None:
    h.controller.on_profile_will_close()
    assert not h.tracker.is_active
    assert h.timers.timers == []


def test_shutdown_is_idempotent(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    h.enter_review()
    h.controller.shutdown(EndReason.RECONFIGURED)
    h.controller.shutdown(EndReason.RECONFIGURED)
    assert caplog.text.count("ended (reconfigured)") == 1
    assert h.timers.running == []
    assert all(t.deleted for t in h.timers.timers)


def test_timer_not_created_twice_while_session_active(h: Harness) -> None:
    h.enter_review()
    for card_id in range(2, 10):
        h.review(FakeCard(card_id))
    assert len(h.timers.timers) == 1


# -- Inactivity via timer ticks ------------------------------------------------------


def test_inactivity_logged_once_per_idle_period(
    h: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    h.enter_review()
    h.idle(THRESHOLD - 1)
    assert inactivity_logs(caplog) == []
    h.idle(1)
    assert len(inactivity_logs(caplog)) == 1
    h.idle(THRESHOLD * 5)
    assert len(inactivity_logs(caplog)) == 1
    assert (
        "Distraction incident 1 in review session 1: inactivity: no review activity for "
        "60.0 s (fixed threshold 60.0 s, phase=question)."
    ) in caplog.text


def test_activity_resumption_rearms_detection(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    h.enter_review()
    h.idle(THRESHOLD)
    h.controller.on_answer_shown(CARD)  # user comes back
    h.idle(THRESHOLD - 1)
    assert len(inactivity_logs(caplog)) == 1
    h.idle(1)
    assert len(inactivity_logs(caplog)) == 2
    assert "phase=answer" in inactivity_logs(caplog)[1]


def test_steady_reviewing_never_triggers_inactivity(
    h: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    h.enter_review()
    for card_id in range(2, 50):
        h.idle(THRESHOLD - 10)
        h.review(FakeCard(card_id))
    assert inactivity_logs(caplog) == []


def test_tick_after_session_end_stops_stray_timer(h: Harness) -> None:
    h.enter_review()
    timer = h.timers.timers[0]
    h.tracker.end_session(EndReason.LEFT_REVIEW)  # ended behind the controller's back
    timer.fire()
    assert timer.stopped
    assert timer.deleted


# -- Phase 2: focus, dialogs, listeners, adaptive logging --------------------------------------


def test_focus_loss_logged_and_return_reported(
    h: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    h.enter_review()
    h.switch_away()
    h.idle(4)
    assert h.received == []
    h.idle(1)
    assert [e.kind for e in h.received] == [DistractionKind.FOCUS_LOSS]
    assert (
        "Distraction incident 1 in review session 1: focus loss: Anki not active for 5.0 s "
        "(grace 5 s, phase=question)."
    ) in caplog.text
    h.idle(10)
    h.come_back()
    assert "Returned to Anki after 15.0 s away." in caplog.text


def test_brief_switch_only_logged_at_debug(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    h.enter_review()
    h.switch_away()
    h.idle(2)
    h.come_back()
    assert h.received == []
    record = next(r for r in caplog.records if "Brief focus change" in r.getMessage())
    assert record.levelno == logging.DEBUG


def test_overlap_logged_as_continuation(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    h.enter_review()
    h.switch_away()
    h.idle(60)
    assert [(e.kind, e.new_incident) for e in h.received] == [
        (DistractionKind.FOCUS_LOSS, True),
        (DistractionKind.INACTIVITY, False),
    ]
    assert "Distraction incident 1 in review session 1 (continued): inactivity" in caplog.text


def test_session_starting_while_app_inactive_counts_as_away(h: Harness) -> None:
    h.app_active = False  # e.g. config saved mid-review while another app is in front
    h.state = "review"
    h.controller.resume_if_reviewing()
    h.idle(5)
    assert [e.kind for e in h.received] == [DistractionKind.FOCUS_LOSS]


def test_app_state_changes_outside_review_are_ignored(h: Harness) -> None:
    h.switch_away()
    h.come_back()
    h.enter_review()
    assert not h.tracker.is_away
    h.idle(30)
    assert h.received == []


def test_focus_detection_stops_when_session_ends(h: Harness) -> None:
    h.enter_review()
    h.leave_review()
    h.switch_away()
    h.idle(30)
    assert h.received == []
    assert h.timers.running == []


def test_anki_dialog_is_not_focus_loss_or_idle(h: Harness) -> None:
    h.enter_review()
    h.in_dialog = True  # browser / editor open; Anki stays the active app
    h.idle(600)
    assert h.received == []


def test_audio_pauses_inactivity(h: Harness) -> None:
    h.enter_review()
    h.audio = True
    h.idle(300)
    assert h.received == []
    h.audio = False
    h.idle(60)
    assert [e.kind for e in h.received] == [DistractionKind.INACTIVITY]


def test_failing_listener_is_contained(h: Harness, caplog: pytest.LogCaptureFixture) -> None:
    def broken(event: DistractionEvent) -> None:
        raise RuntimeError("boom")

    received: list[DistractionEvent] = []
    controller = ReviewSessionController(
        h.tracker,
        current_state=lambda: h.state,
        start_timer=h.timers,
        logger=logging.getLogger("test.controller"),
        distraction_listeners=[broken, received.append],
    )
    h.state = "review"
    controller.resume_if_reviewing()
    for _ in range(60):
        h.clock.advance(1)
        h.timers.tick()
    assert len(received) == 1
    assert "Distraction listener failed." in caplog.text


def test_adaptive_switch_and_history_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="test.controller")
    h = Harness(adaptive=True)
    h.enter_review(FakeCard(1))
    for card_id in range(2, 23):
        h.review(FakeCard(card_id), seconds=8)
    assert caplog.text.count("Question-phase inactivity threshold is now adaptive: 25.0 s") == 1
    assert caplog.text.count("Answer-phase inactivity threshold is now adaptive: 25.0 s") == 1
    assert "Question phase took 4.0 s: recorded." in caplog.text
    h.leave_review()
    assert "Adaptive timing history: question 21/100, answer 21/100 observations." in caplog.text


def test_profile_close_clears_adaptive_history(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.INFO, logger="test.controller")
    h = Harness(adaptive=True)
    h.enter_review(FakeCard(1))
    for card_id in range(2, 6):
        h.review(FakeCard(card_id), seconds=4)
    assert h.history.count(ReviewPhase.QUESTION) == 4
    h.controller.on_profile_will_close()
    assert h.history.count(ReviewPhase.QUESTION) == 0
    assert "Adaptive timing history cleared (profile closed)." in caplog.text


def test_phase2_logs_contain_no_card_ids(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG, logger="test.controller")
    h = Harness(adaptive=True)
    h.enter_review()
    h.review(CARD, seconds=6)
    h.switch_away()
    h.idle(70)
    h.come_back()
    h.leave_review()
    assert str(CARD.id) not in caplog.text
