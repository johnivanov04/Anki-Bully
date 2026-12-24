"""Phase 5 end to end through the add-on with fake Anki: analytics, saved timings,
profile isolation, opt-in/out, deletion, configuration restarts and privacy.

Storage runs inline (``tests/conftest.py``) in a temporary add-ons folder.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from anki_bully.core.adaptive import TimingHistory
from anki_bully.core.analytics import Category, ResponseOutcome, SessionStatus
from anki_bully.core.breaks import BreakTimer
from anki_bully.core.common import ReviewPhase
from anki_bully.core.distraction import DistractionKind
from anki_bully.core.interventions import InterventionMemory
from anki_bully.core.report import DateRange, Period, ResponseRow, SessionRow
from anki_bully.core.storage import ANALYTICS_FILE, TIMINGS_FILE, AnalyticsStore, profile_dir
from anki_bully.integration import addon
from anki_bully.integration.addon import ReportHooks
from tests.conftest import TEST_NOW
from tests.fakes import FakeAnki, FakeCard

MODULE = "anki_bully"
ALL = DateRange(None, date(2100, 1, 1))
CARD_1 = FakeCard(1_700_000_000_123)
CARD_2 = FakeCard(1_700_000_000_456)
SECRET = "Secret chemistry message"
FL, IA = DistractionKind.FOCUS_LOSS, DistractionKind.INACTIVITY


class FakeReport:
    instances: list[FakeReport] = []  # noqa: RUF012 (reset per test)

    def __init__(self, parent: Any, hooks: ReportHooks) -> None:
        self.hooks = hooks
        self.is_open = False
        self.raised = 0
        FakeReport.instances.append(self)

    def show(self) -> None:
        self.is_open = True

    def bring_to_front(self) -> None:
        self.raised += 1

    def close(self) -> None:
        if self.is_open:
            self.is_open = False
            self.hooks.on_closed()


@pytest.fixture(autouse=True)
def _reset(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(addon, "_next_session_id", 1)
    monkeypatch.setattr(addon, "_history", TimingHistory())
    monkeypatch.setattr(addon, "_breaks", BreakTimer())
    monkeypatch.setattr(addon, "_intervention_memory", InterventionMemory())
    monkeypatch.setattr(addon, "_report_factory", FakeReport)
    monkeypatch.setattr(FakeReport, "instances", [])
    yield
    addon.teardown()


@pytest.fixture
def log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG)
    return caplog


EXACT = {
    "enabled": True,
    "inactivity_threshold_seconds": 10,
    "adaptive_inactivity": False,
    "intervention_cooldown_seconds": 0,
    "system_notifications": True,
    "custom_messages": {"inactivity": [], "focus_loss": [], "any": [SECRET]},
    "personality": "custom",
}


def start(monkeypatch: pytest.MonkeyPatch, **config: Any) -> FakeAnki:
    anki = FakeAnki(monkeypatch, {**EXACT, **config})
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)
    return anki


def user_files(anki: FakeAnki) -> Path:
    return Path(anki.mw.addonManager.addonsFolder(MODULE)) / "user_files"


def folder(anki: FakeAnki, profile: str = "User 1") -> Path | None:
    return profile_dir(user_files(anki), profile, create=False)


def sessions(anki: FakeAnki, profile: str = "User 1") -> list[SessionRow]:
    found = folder(anki, profile)
    return [] if found is None else AnalyticsStore(found / ANALYTICS_FILE).sessions(ALL)


def responses(anki: FakeAnki, profile: str = "User 1") -> list[ResponseRow]:
    found = folder(anki, profile)
    return [] if found is None else AnalyticsStore(found / ANALYTICS_FILE).responses(ALL)


def files(anki: FakeAnki) -> list[Path]:
    root = user_files(anki)
    return sorted(p for p in root.rglob("*") if p.is_file()) if root.exists() else []


def save(anki: FakeAnki, **changes: Any) -> None:
    raw = {**(anki.mw.addonManager.config or {}), **changes}
    anki.mw.addonManager.save_config_in_editor(MODULE, raw)


def inactivity_then_answer(anki: FakeAnki) -> None:
    """t=0 review; inactivity detected at 10 s with a message; answer at 15 s; grade at 17 s."""
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(15)
    anki.show_answer(CARD_1)
    anki.wait(2)
    anki.answer(CARD_1)


def away_with_message(anki: FakeAnki) -> None:
    """Next card; away for 30 s (detected after the 5 s grace, OS notification), then
    3 s back before revealing the answer."""
    anki.show_question(CARD_2)
    anki.switch_away()
    anki.wait(30)
    anki.come_back()
    anki.wait(3)
    anki.show_answer(CARD_2)
    anki.answer(CARD_2)


# -- Opt-in ---------------------------------------------------------------------------------------


def test_nothing_is_stored_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = FakeAnki(monkeypatch, {"enabled": True, "inactivity_threshold_seconds": 10})
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)
    inactivity_then_answer(anki)
    anki.wait(120)
    anki.move_to_state("overview")
    anki.switch_profile("User 2")
    assert files(anki) == []
    assert not user_files(anki).exists()


def test_a_session_is_recorded_exactly(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    inactivity_then_answer(anki)
    away_with_message(anki)
    anki.move_to_state("overview")
    (row,) = sessions(anki)
    assert row.status is SessionStatus.COMPLETE
    assert row.end_reason == "left_review"
    assert row.local_date == TEST_NOW.date()
    assert row.total_seconds == 50
    # 0-10 focus; 10-15 inactive; 15-22 focus (5 s grace while away); 22-47 away; 47-50 focus.
    assert row.seconds[Category.FOCUSED] == 20
    assert row.seconds[Category.DISTRACTED] == 30
    assert row.distracted_by_kind == {IA: 5.0, FL: 25.0, DistractionKind.PHONE: 0.0}
    assert sum(row.seconds.values()) == row.total_seconds
    assert row.review_attempts == 2
    assert row.incidents == 2
    # While away, inactivity is detected too (at 27 s): one incident, two episodes.
    assert row.episodes == {IA: 2, FL: 1, DistractionKind.PHONE: 0}
    assert row.interventions == 2
    assert row.interventions_confirmed == 2
    assert row.longest_focus_seconds == 10
    resumed = [(r.kind, r.outcome, r.resume_seconds, r.return_seconds) for r in responses(anki)]
    assert resumed == [
        (IA, ResponseOutcome.RESUMED, 5.0, None),
        (FL, ResponseOutcome.RESUMED, 28.0, 25.0),
    ]


def test_the_report_shows_the_saved_session(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    inactivity_then_answer(anki)
    anki.move_to_state("overview")
    anki.bully_menu.action("Focus Report").trigger()
    window = FakeReport.instances[-1]
    result = window.hooks.load_report(Period.TODAY)
    assert result.report is not None
    totals = result.report.totals
    assert (totals.sessions, totals.review_attempts, totals.incidents) == (1, 1, 1)
    assert totals.time(Category.FOCUSED) == 12
    status = window.hooks.data.status()
    assert status is not None
    assert status.analytics_on
    assert status.analytics_stored
    anki.bully_menu.action("Focus Report").trigger()
    assert len(FakeReport.instances) == 1, "one report window at a time"
    assert window.raised == 1


def test_the_report_includes_the_session_in_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(20)
    report = addon._load_report(Period.TODAY).report
    assert report is not None
    assert report.totals.sessions == 1
    assert report.totals.total_seconds == 20
    assert report.totals.incomplete_sessions == 0, "running, not incomplete"


def test_checkpoints_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(59)
    assert sessions(anki) == [], "nothing written before the first checkpoint"
    anki.wait(1)
    (row,) = sessions(anki)
    assert row.status is SessionStatus.IN_PROGRESS
    assert row.total_seconds == 60
    anki.wait(59)
    assert sessions(anki)[0].total_seconds == 60
    anki.wait(1)
    assert sessions(anki)[0].total_seconds == 120


def test_short_empty_sessions_are_not_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(3)
    anki.move_to_state("overview")
    assert files(anki) == []


# -- Opt-out, deletion, disabling -----------------------------------------------------------------


def test_turning_analytics_off_stops_writes_immediately(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(61)
    before = {p: p.read_bytes() for p in files(anki)}
    save(anki, analytics_enabled=False)
    assert addon.active_controller() is not None
    assert addon.active_controller().tracker.is_active, "the review session continues"  # type: ignore[union-attr]
    anki.wait(120)
    anki.move_to_state("overview")
    after = {p: p.read_bytes() for p in files(anki)}
    assert after == before, "nothing written after turning analytics off"
    report = addon._load_report(Period.TODAY).report
    assert report is not None
    assert report.totals.incomplete_sessions == 1, "kept, shown as incomplete"


def test_turning_analytics_on_mid_session_records_from_then(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(30)
    save(anki, analytics_enabled=True)
    anki.wait(20)
    anki.move_to_state("overview")
    (row,) = sessions(anki)
    assert row.total_seconds == 20


def test_deleting_removes_everything_and_pending_data_isnt_rewritten(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    inactivity_then_answer(anki)
    anki.move_to_state("overview")
    anki.move_to_state("review", first_card=CARD_2)
    anki.wait(90)  # one checkpoint of this session is saved
    assert len(sessions(anki)) == 2
    addon.delete_analytics()
    data = folder(anki)
    assert data is not None
    assert [p.name for p in data.iterdir()] == [], "database and side files are gone"
    anki.wait(10)
    anki.move_to_state("overview")
    (row,) = sessions(anki)
    assert row.total_seconds == 10, "only time after the deletion"


def test_disabling_the_add_on_finishes_the_record_and_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(40)
    save(anki, enabled=False)
    (row,) = sessions(anki)
    assert row.status is SessionStatus.COMPLETE
    assert row.end_reason == "reconfigured"
    assert row.total_seconds == 40
    before = {p: p.read_bytes() for p in files(anki)}
    anki.wait(100)
    anki.answer(CARD_1)
    anki.move_to_state("overview")
    assert {p: p.read_bytes() for p in files(anki)} == before


# -- Configuration restarts -----------------------------------------------------------------------


def test_a_settings_change_mid_review_doesnt_add_a_session_or_incident(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    anki.move_to_state("review", first_card=CARD_1)
    anki.switch_away()
    anki.wait(10)  # away detected at 5 s, inactivity at 10 s
    save(anki, focus_loss_grace_seconds=6)  # tracking restarts while away
    anki.wait(20)  # both detected again in the new tracker session (16 s, 20 s)
    anki.come_back()
    # The restarted tracker doesn't know the card that was on screen (a Phase 3.1
    # limitation), so its grade isn't counted; the next card is.
    anki.answer(CARD_1)
    anki.show_question(CARD_2)
    anki.show_answer(CARD_2)
    anki.answer(CARD_2)
    anki.move_to_state("overview")
    (row,) = sessions(anki)
    assert row.incidents == 1
    assert row.episodes == {FL: 1, IA: 1, DistractionKind.PHONE: 0}, (
        "re-detections aren't new episodes"
    )
    assert row.total_seconds == 30
    assert row.review_attempts == 1
    assert len(responses(anki)) == 1


def test_alert_changes_dont_touch_the_record(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(20)
    save(anki, personality="strict", persist_adaptive_history=True)
    anki.wait(20)
    anki.move_to_state("overview")
    (row,) = sessions(anki)
    assert row.total_seconds == 40
    assert row.end_reason == "left_review"


# -- Breaks, previews, calendar -------------------------------------------------------------------


def test_breaks_are_their_own_category(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(5)
    anki.bully_menu.action("Take a 1-minute break").trigger()
    anki.wait(69)  # the break ends after 60 s; 9 s later still under the 10 s threshold
    anki.show_answer(CARD_1)
    anki.answer(CARD_1)
    anki.move_to_state("overview")
    (row,) = sessions(anki)
    assert row.seconds[Category.BREAK] == 60
    assert row.seconds[Category.FOCUSED] == 14
    assert row.incidents == 0, "nothing detected during the break"


def test_previews_are_never_counted(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    anki.move_to_state("review", first_card=CARD_1)
    previews = addon._make_previews(anki.mw)
    previews.test_notification("hello")
    previews.test_voice("hello", 0.0)
    anki.wait(12)
    anki.answer(CARD_1)
    anki.move_to_state("overview")
    (row,) = sessions(anki)
    assert row.interventions == 1, "only the real inactivity message"


def test_a_session_across_midnight_belongs_to_the_day_it_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = {"now": datetime(2026, 3, 9, 23, 59, 30, tzinfo=UTC)}
    monkeypatch.setattr(addon, "_wall_clock", lambda: clock["now"])
    anki = start(monkeypatch, analytics_enabled=True)
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(30)
    clock["now"] += timedelta(hours=-5)  # the wall clock jumps back (time zone change)
    anki.wait(60)
    anki.move_to_state("overview")
    (row,) = sessions(anki)
    assert row.local_date == date(2026, 3, 9)
    assert row.total_seconds == 90, "durations come from the monotonic clock"


# -- Profiles -------------------------------------------------------------------------------------


def test_profiles_are_completely_separate(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True, persist_adaptive_history=True)
    inactivity_then_answer(anki)
    anki.move_to_state("overview")
    addon.timing_history().add(ReviewPhase.QUESTION, 7.0)
    learned = addon.timing_history().samples(ReviewPhase.QUESTION)
    anki.switch_profile("User 2")
    assert addon.timing_history().count(ReviewPhase.QUESTION) == 0, "not User 1's timings"
    anki.move_to_state("review", first_card=CARD_2)
    anki.wait(30)
    anki.move_to_state("overview")
    one, two = folder(anki, "User 1"), folder(anki, "User 2")
    assert one is not None
    assert two is not None
    assert one != two
    assert [r.total_seconds for r in sessions(anki, "User 1")] == [17]
    assert [r.total_seconds for r in sessions(anki, "User 2")] == [30]
    report = addon._load_report(Period.ALL_TIME).report
    assert report is not None
    assert report.totals.sessions == 1
    anki.switch_profile("User 1")
    assert addon.timing_history().samples(ReviewPhase.QUESTION) == learned


def test_pending_writes_land_in_the_closing_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(30)
    anki.switch_profile("User 2")  # ends the session while switching
    assert [r.total_seconds for r in sessions(anki, "User 1")] == [30]
    assert folder(anki, "User 2") is None


def test_the_report_window_closes_with_the_profile(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    addon.open_report()
    window = FakeReport.instances[-1]
    anki.switch_profile("User 2")
    assert not window.is_open
    assert addon.report_window() is None


def test_profile_opened_after_setup_like_at_anki_startup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = FakeAnki(monkeypatch, {**EXACT, "persist_adaptive_history": True})
    anki.mw.pm.name = None  # Anki loads add-ons before the profile
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)
    assert addon.profile_data() is None
    anki.open_profile("User 1")
    data = addon.profile_data()
    assert data is not None
    assert data.persisting


# -- Saved learned timings ------------------------------------------------------------------------


def review_cards(anki: FakeAnki, count: int, seconds: int = 4) -> None:
    for n in range(count):
        card = FakeCard(100 + n)
        anki.show_question(card)
        anki.wait(seconds)
        anki.show_answer(card)
        anki.wait(2)
        anki.answer(card)


def test_learned_timings_survive_a_restart_only_when_saved(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch, persist_adaptive_history=True)
    anki.move_to_state("review", first_card=FakeCard(99))
    review_cards(anki, 5)
    anki.move_to_state("overview")
    learned = addon.timing_history().samples(ReviewPhase.QUESTION)
    assert len(learned) == 5
    assert all(f.name != ANALYTICS_FILE for f in files(anki)), "independent of analytics"
    # Quit and start Anki again (new process: empty memory).
    anki.close_profile()
    assert addon.timing_history().count(ReviewPhase.QUESTION) == 0
    addon.teardown()
    monkeypatch.setattr(addon, "_history", TimingHistory())
    anki.mw.pm.name = None
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)
    anki.open_profile("User 1")
    assert addon.timing_history().samples(ReviewPhase.QUESTION) == learned


def test_memory_only_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    anki.move_to_state("review", first_card=FakeCard(99))
    review_cards(anki, 3)
    anki.switch_profile("User 1")
    assert addon.timing_history().count(ReviewPhase.QUESTION) == 0
    assert files(anki) == []


def test_turning_saving_off_deletes_the_saved_copy_but_keeps_learning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch, persist_adaptive_history=True)
    anki.move_to_state("review", first_card=FakeCard(99))
    review_cards(anki, 3)
    anki.move_to_state("overview")
    data = folder(anki)
    assert data is not None
    assert (data / TIMINGS_FILE).exists()
    save(anki, persist_adaptive_history=False)
    assert not (data / TIMINGS_FILE).exists()
    assert addon.timing_history().count(ReviewPhase.QUESTION) == 3, "still learning in memory"


def test_reset_learned_timings(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, persist_adaptive_history=True, analytics_enabled=True)
    anki.move_to_state("review", first_card=FakeCard(99))
    review_cards(anki, 3)
    anki.move_to_state("overview")
    addon.reset_learned_timings()
    assert addon.timing_history().count(ReviewPhase.QUESTION) == 0
    data = folder(anki)
    assert data is not None
    assert not (data / TIMINGS_FILE).exists()
    assert (data / ANALYTICS_FILE).exists(), "analytics aren't affected"


def test_learning_status(monkeypatch: pytest.MonkeyPatch) -> None:
    start(monkeypatch, adaptive_inactivity=True)
    for _ in range(25):
        addon.timing_history().add(ReviewPhase.QUESTION, 8.0)
    status = addon.learning_status()
    question, answer = status.phases
    assert question.learned
    assert question.threshold_seconds == 25.0
    assert not answer.learned
    assert answer.threshold_seconds == 10.0


# -- Failures and privacy -------------------------------------------------------------------------


def test_storage_failures_never_interrupt_review(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = FakeAnki(monkeypatch, {**EXACT, "analytics_enabled": True})
    target = user_files(anki)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("not a folder")  # user_files can't be created
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)
    inactivity_then_answer(anki)
    anki.wait(70)
    anki.move_to_state("overview")
    assert anki.tooltips, "interventions still happened"
    assert "Saving focus data failed (StorageError)." in log.text
    result = addon._load_report(Period.TODAY)
    assert result.report is None
    assert result.problem


def test_nothing_identifying_is_stored_or_logged(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, analytics_enabled=True, persist_adaptive_history=True)
    inactivity_then_answer(anki)
    away_with_message(anki)
    anki.move_to_state("overview")
    anki.close_profile()
    stored = b"".join(p.read_bytes() for p in files(anki))
    assert stored
    for forbidden in (
        str(CARD_1.id),
        str(CARD_2.id),
        SECRET,
        "User 1",
        "chemistry",
    ):
        assert forbidden.encode() not in stored, forbidden
        assert forbidden not in log.text, forbidden
    paths = " ".join(str(p) for p in files(anki))
    assert "User 1" not in paths
    assert all(user_files(anki) in p.parents for p in files(anki)), "only under user_files"


def test_hooks_are_registered_once_and_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    assert anki.hooks.profile_did_open.count() == 1
    save(anki, inactivity_threshold_seconds=20)
    assert anki.hooks.profile_did_open.count() == 1
    addon.teardown()
    assert anki.hooks.profile_did_open.count() == 0


# -- Opt-out saved together with switching off (Phase 5 finalization) ------------------------------


def test_switching_off_together_with_analytics_writes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(40)  # before the first checkpoint: nothing on disk yet
    save(anki, enabled=False, analytics_enabled=False)
    anki.wait(100)
    anki.move_to_state("overview")
    assert files(anki) == []


def test_switching_off_together_with_remembering_keeps_no_timings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch, persist_adaptive_history=True)
    anki.move_to_state("review", first_card=FakeCard(99))
    review_cards(anki, 3)
    anki.move_to_state("overview")
    data = folder(anki)
    assert data is not None
    assert (data / TIMINGS_FILE).exists()
    review_cards_outside = addon.timing_history()
    review_cards_outside.add(ReviewPhase.QUESTION, 9.0)  # changed since the last save
    save(anki, enabled=False, persist_adaptive_history=False)
    assert not (data / TIMINGS_FILE).exists(), "deleted, not saved once more"


def test_nothing_is_recorded_while_switched_off_even_with_the_report_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch, enabled=False, analytics_enabled=True)
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(200)
    anki.answer(CARD_1)
    anki.move_to_state("overview")
    report = addon._load_report(Period.ALL_TIME).report
    assert report is not None
    assert report.empty
    assert files(anki) == []


# -- Add-on updates and removal (v0.3.0) ---------------------------------------------------------


def test_an_update_releases_open_files_and_holds_writes_until_done(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Windows can't move or delete open files, and Anki replaces the folder on update."""
    anki = start(monkeypatch, analytics_enabled=True, persist_adaptive_history=True)
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(61)  # a checkpoint opened the databases
    data = addon.profile_data()
    assert data is not None
    assert data._analytics is not None
    assert data._analytics._conn is not None
    anki.hooks.addon_manager_will_install_addon(anki.mw.addonManager, "some_other_addon")
    assert data._analytics._conn is not None, "other add-ons' updates don't matter"
    anki.hooks.addon_manager_will_install_addon(anki.mw.addonManager, MODULE)
    assert data._analytics._conn is None, "released before Anki moves the folder"
    before = {p: p.read_bytes() for p in files(anki)}
    anki.wait(61)  # a checkpoint is due, but writes are held during the update
    assert {p: p.read_bytes() for p in files(anki)} == before
    anki.hooks.addon_manager_did_install_addon(anki.mw.addonManager, MODULE)
    (row,) = sessions(anki)
    assert row.total_seconds == 120, "the held checkpoint (at 120 s) went ahead: nothing lost"


def test_removing_the_add_on_stops_it_before_its_folder_goes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch, analytics_enabled=True)
    anki.move_to_state("review", first_card=CARD_1)
    anki.wait(30)
    anki.hooks.addons_dialog_will_delete_addons(object(), ["another_addon"])
    assert addon.active_controller() is not None
    anki.hooks.addons_dialog_will_delete_addons(object(), [MODULE])
    assert addon.active_controller() is None
    assert [a.text() for a in anki.mw.form.menuTools.actions] == [], "menu removed"
    assert [r.total_seconds for r in sessions(anki)] == [30], "the session was saved first"
    import shutil

    shutil.rmtree(user_files(anki))  # Anki removes the folder
    anki.wait(120)
    anki.answer(CARD_1)
    anki.move_to_state("overview")
    assert not user_files(anki).exists(), "nothing recreates the removed folder"
    assert anki.hooks.addon_manager_will_install_addon.count() == 0
