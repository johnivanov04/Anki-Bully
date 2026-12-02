"""Integration tests for add-on setup against a fake ``aqt`` and main window."""

from __future__ import annotations

import importlib
import logging
from collections.abc import Iterator
from typing import Any

import pytest

import anki_bully
from anki_bully.core.config import AddonConfig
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
    ),
    1,
)
NO_HOOKS = dict.fromkeys(ALL_HOOKS_ONCE, 0)


@pytest.fixture(autouse=True)
def _reset_addon_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    # Depends on monkeypatch so teardown runs while the fake aqt is still installed.
    monkeypatch.setattr(addon, "_next_session_id", 1)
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
    return addon.setup(mw, MODULE, clock=clock or FakeClock())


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
    clock = FakeClock()
    anki = make_anki(monkeypatch, {"enabled": True, "inactivity_threshold_seconds": 10})
    run_setup(anki, clock)

    first, second = FakeCard(101), FakeCard(202)
    anki.move_to_state("review", first_card=first)
    clock.advance(3)
    anki.show_answer(first)
    clock.advance(1)
    anki.answer(first)
    anki.show_question(second)

    for _ in range(15):  # 15 s idle on the question, one tick per second
        clock.advance(1)
        anki.timers.tick()

    anki.show_answer(second)
    anki.answer(second)
    anki.move_to_state("overview")  # queue finished

    text = caplog_info.text
    assert text.count("Review session 1 started") == 1
    assert text.count("Inactivity detected in review session 1") == 1
    assert "Review session 1 ended (left_review): 2 review(s) in 19s" in text
    assert "1 inactivity event(s)" in text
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
