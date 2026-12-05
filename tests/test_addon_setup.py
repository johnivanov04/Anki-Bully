"""Integration tests for add-on setup against a fake ``aqt`` and main window."""

from __future__ import annotations

import importlib
import logging
from collections.abc import Iterator
from typing import Any

import pytest

import anki_bully
from anki_bully.core.adaptive import ThresholdSource, TimingHistory
from anki_bully.core.breaks import BreakTimer
from anki_bully.core.common import ReviewPhase
from anki_bully.core.config import AddonConfig
from anki_bully.core.interventions import InterventionMemory
from anki_bully.integration import addon
from tests.fakes import FakeAnki, FakeCard, FakeClock

MODULE = "anki_bully"
ALL_HOOKS_ONCE = dict.fromkeys(
    (
        "state_did_change",
        "reviewer_did_show_question",
        "reviewer_did_show_answer",
        "reviewer_did_answer_card",
        "reviewer_will_end",
        "profile_will_close",
        "profile_did_open",
    ),
    1,
)
NO_HOOKS = dict.fromkeys(ALL_HOOKS_ONCE, 0)


@pytest.fixture(autouse=True)
def _reset_addon_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # Depends on monkeypatch so teardown runs while the fake aqt is still installed.
    monkeypatch.setattr(addon, "_next_session_id", 1)
    monkeypatch.setattr(addon, "_history", TimingHistory())
    monkeypatch.setattr(addon, "_breaks", BreakTimer())
    monkeypatch.setattr(addon, "_intervention_memory", InterventionMemory())
    yield
    addon.teardown()


@pytest.fixture
def caplog_info(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.INFO)
    return caplog


def make_anki(monkeypatch: pytest.MonkeyPatch, config: dict[str, Any] | None = None) -> FakeAnki:
    return FakeAnki(monkeypatch, {"enabled": True} if config is None else config)


def run_setup(anki: FakeAnki, clock: FakeClock | None = None) -> AddonConfig:
    mw: Any = anki.mw
    return addon.setup(mw, MODULE, clock=clock or anki.clock)


def test_package_imports_without_anki() -> None:
    importlib.reload(anki_bully)
    assert anki_bully.__version__


# -- Setup and configuration ---------------------------------------------------------


def test_setup_reads_config_for_given_module(
    monkeypatch: pytest.MonkeyPatch, caplog_info: pytest.LogCaptureFixture
) -> None:
    anki = make_anki(monkeypatch, {"enabled": False})
    config = run_setup(anki)
    assert config == AddonConfig(enabled=False)
    assert anki.mw.addonManager.requested_modules == [MODULE]
    assert "enabled=False" in caplog_info.text


def test_setup_logs_config_warnings(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    anki = make_anki(monkeypatch, {"enabled": "nope", "inactivity_threshold_seconds": 1})
    with caplog.at_level(logging.WARNING):
        config = run_setup(anki)
    assert config == AddonConfig()
    assert "'enabled' must be true or false" in caplog.text
    assert "'inactivity_threshold_seconds' must be a number" in caplog.text


def test_enabled_setup_registers_each_hook_once(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = make_anki(monkeypatch)
    run_setup(anki)
    assert anki.hooks.counts() == ALL_HOOKS_ONCE
    assert addon.active_controller() is not None
    assert MODULE in anki.mw.addonManager.config_updated_actions


def test_disabled_config_registers_nothing(
    monkeypatch: pytest.MonkeyPatch, caplog_info: pytest.LogCaptureFixture
) -> None:
    anki = make_anki(monkeypatch, {"enabled": False})
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    assert anki.hooks.counts() == NO_HOOKS
    assert anki.timers.timers == []
    assert addon.active_controller() is None
    assert "Review session tracking disabled by configuration." in caplog_info.text


def test_timer_uses_anki_progress_timer(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = make_anki(monkeypatch)
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    assert anki.mw.progress.calls == [(1000, True, True, anki.mw)]


# -- Repeated initialization and teardown ----------------------------------------------


def test_repeated_setup_does_not_duplicate_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = make_anki(monkeypatch)
    for _ in range(3):
        run_setup(anki)
    assert anki.hooks.counts() == ALL_HOOKS_ONCE


def test_repeated_setup_mid_review_restarts_session_cleanly(
    monkeypatch: pytest.MonkeyPatch, caplog_info: pytest.LogCaptureFixture
) -> None:
    anki = make_anki(monkeypatch)
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    first_timer = anki.timers.timers[0]

    run_setup(anki)

    assert first_timer.stopped
    assert first_timer.deleted
    assert len(anki.timers.running) == 1
    assert "Review session 1 ended (reconfigured)" in caplog_info.text
    assert "Review session 2 started" in caplog_info.text  # numbering continues
    controller = addon.active_controller()
    assert controller is not None
    assert controller.tracker.is_active


def test_teardown_removes_everything_and_is_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = make_anki(monkeypatch)
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    addon.teardown()
    addon.teardown()
    assert anki.hooks.counts() == NO_HOOKS
    assert anki.timers.running == []
    assert addon.active_controller() is None


# -- Live config changes -------------------------------------------------------------


def test_disabling_via_config_editor_removes_hooks(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = make_anki(monkeypatch)
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    anki.mw.addonManager.save_config_in_editor(MODULE, {"enabled": False})
    assert anki.hooks.counts() == NO_HOOKS
    assert anki.timers.running == []


def test_enabling_via_config_editor_mid_review_starts_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = make_anki(monkeypatch, {"enabled": False})
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    anki.mw.addonManager.save_config_in_editor(
        MODULE, {"enabled": True, "inactivity_threshold_seconds": 30}
    )
    assert anki.hooks.counts() == ALL_HOOKS_ONCE
    controller = addon.active_controller()
    assert controller is not None
    assert controller.tracker.is_active
    assert controller.tracker.inactivity_threshold_seconds == 30


# -- End-to-end review flows through hooks ---------------------------------------------


def test_full_review_session_through_hooks(
    monkeypatch: pytest.MonkeyPatch, caplog_info: pytest.LogCaptureFixture
) -> None:
    anki = make_anki(monkeypatch, {"enabled": True, "inactivity_threshold_seconds": 10})
    run_setup(anki)

    first, second = FakeCard(101), FakeCard(202)
    anki.move_to_state("review", first_card=first)
    anki.wait(3)
    anki.show_answer(first)
    anki.wait(1)
    anki.answer(first)
    anki.show_question(second)
    anki.wait(15)  # idle on the question
    anki.show_answer(second)
    anki.answer(second)
    anki.move_to_state("overview")  # queue finished

    text = caplog_info.text
    assert text.count("Review session 1 started") == 1
    assert text.count("Distraction incident 1 in review session 1: inactivity") == 1
    assert "Review session 1 ended (left_review): 2 review(s) in 19s" in text
    assert "1 distraction incident(s) (inactivity signals 1, focus-loss signals 0)" in text
    assert anki.timers.running == []


def test_profile_switch_and_reopen(
    monkeypatch: pytest.MonkeyPatch, caplog_info: pytest.LogCaptureFixture
) -> None:
    anki = make_anki(monkeypatch)
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    anki.close_profile()
    assert anki.timers.running == []
    assert "ended (profile_closed)" in caplog_info.text

    # The next profile opens; hooks are still installed exactly once.
    anki.move_to_state("deckBrowser")
    anki.move_to_state("review", first_card=FakeCard(2))
    assert anki.hooks.counts() == ALL_HOOKS_ONCE
    assert "Review session 2 started" in caplog_info.text
    assert len(anki.timers.running) == 1


# -- Phase 2: focus signal wiring, history lifetime, end-to-end flows -----------------------


def app_slots(anki: FakeAnki) -> int:
    return len(anki.mw.app.applicationStateChanged.slots)


def review_cards(anki: FakeAnki, count: int, think: int = 6, decide: int = 2) -> None:
    for i in range(count):
        card = FakeCard(10_000 + i)
        anki.show_question(card)
        anki.wait(think)
        anki.show_answer(card)
        anki.wait(decide)
        anki.answer(card)


def test_app_state_signal_connected_once(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = make_anki(monkeypatch)
    for _ in range(3):
        run_setup(anki)
    assert app_slots(anki) == 1
    addon.teardown()
    addon.teardown()
    assert app_slots(anki) == 0


def test_disabled_mode_connects_nothing_and_clears_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    addon.timing_history().add(ReviewPhase.QUESTION, 5.0)
    anki = make_anki(monkeypatch, {"enabled": False})
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    anki.switch_away()
    anki.wait(120)
    assert app_slots(anki) == 0
    assert anki.timers.timers == []
    assert addon.timing_history().count(ReviewPhase.QUESTION) == 0


def test_focus_loss_end_to_end(
    monkeypatch: pytest.MonkeyPatch, caplog_info: pytest.LogCaptureFixture
) -> None:
    anki = make_anki(monkeypatch, {"enabled": True, "focus_loss_grace_seconds": 8})
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    anki.wait(2)
    anki.switch_away()
    anki.wait(7)
    assert "focus loss" not in caplog_info.text
    anki.wait(1)
    assert "focus loss: Anki not active for 8.0 s (grace 8 s, phase=question)" in caplog_info.text
    anki.wait(52)
    anki.come_back()
    anki.move_to_state("overview")
    text = caplog_info.text
    assert "Distraction incident 1 in review session 1 (continued): inactivity" in text
    assert "1 distraction incident(s) (inactivity signals 1, focus-loss signals 1)" in text


def test_focus_loss_detection_can_be_disabled(
    monkeypatch: pytest.MonkeyPatch, caplog_info: pytest.LogCaptureFixture
) -> None:
    anki = make_anki(monkeypatch, {"enabled": True, "focus_loss_detection": False})
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    anki.switch_away()
    anki.wait(30)
    assert "focus loss:" not in caplog_info.text


def test_anki_dialogs_are_not_distractions(
    monkeypatch: pytest.MonkeyPatch, caplog_info: pytest.LogCaptureFixture
) -> None:
    anki = make_anki(monkeypatch)
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    anki.open_dialog()  # e.g. Edit, Browse, Card Info
    anki.wait(600)
    anki.close_dialog()
    assert "Distraction incident" not in caplog_info.text


def test_audio_and_progress_dialogs_are_not_distractions(
    monkeypatch: pytest.MonkeyPatch, caplog_info: pytest.LogCaptureFixture
) -> None:
    anki = make_anki(monkeypatch)
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    anki.start_audio()
    anki.wait(120)
    anki.stop_audio()
    anki.wait(30)
    anki.busy(300)  # progress dialog: Anki skips the add-on's ticks
    anki.wait(20)
    assert "Distraction incident" not in caplog_info.text


def test_history_persists_across_sessions_and_config_changes(
    monkeypatch: pytest.MonkeyPatch, caplog_info: pytest.LogCaptureFixture
) -> None:
    anki = make_anki(monkeypatch)
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    review_cards(anki, 20)
    anki.move_to_state("deckBrowser")
    assert addon.timing_history().count(ReviewPhase.QUESTION) == 20

    anki.mw.addonManager.save_config_in_editor(MODULE, {"enabled": True})  # reconfigure
    assert addon.timing_history().count(ReviewPhase.QUESTION) == 20

    anki.move_to_state("review", first_card=FakeCard(2))
    controller = addon.active_controller()
    assert controller is not None
    current = controller.tracker.current_threshold
    assert current is not None
    assert current.source is ThresholdSource.ADAPTIVE
    anki.wait(24)
    assert "adaptive threshold" not in caplog_info.text
    anki.wait(1)
    assert "inactivity: no review activity for 25.0 s (adaptive threshold 25.0 s" in (
        caplog_info.text
    )


def test_profile_switch_clears_history(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = make_anki(monkeypatch)
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    review_cards(anki, 20)
    anki.close_profile()
    assert addon.timing_history().count(ReviewPhase.QUESTION) == 0
    anki.move_to_state("deckBrowser")
    anki.move_to_state("review", first_card=FakeCard(2))
    controller = addon.active_controller()
    assert controller is not None
    current = controller.tracker.current_threshold
    assert current is not None
    assert current.source is ThresholdSource.FIXED


def test_fixed_mode_via_config(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = make_anki(monkeypatch)
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    review_cards(anki, 20)
    anki.mw.addonManager.save_config_in_editor(
        MODULE, {"enabled": True, "adaptive_inactivity": False}
    )
    anki.show_question(FakeCard(99))
    controller = addon.active_controller()
    assert controller is not None
    current = controller.tracker.current_threshold
    assert current is not None
    assert current.source is ThresholdSource.FIXED
    assert current.seconds == 60


def test_config_change_mid_absence_restarts_cleanly(
    monkeypatch: pytest.MonkeyPatch, caplog_info: pytest.LogCaptureFixture
) -> None:
    anki = make_anki(monkeypatch)
    run_setup(anki)
    anki.move_to_state("review", first_card=FakeCard(1))
    anki.switch_away()
    anki.mw.addonManager.save_config_in_editor(
        MODULE, {"enabled": True, "focus_loss_grace_seconds": 3}
    )
    assert app_slots(anki) == 1
    anki.wait(3)
    assert "Distraction incident 1 in review session 2: focus loss" in caplog_info.text
