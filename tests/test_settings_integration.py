"""Settings window wiring, live config apply, menu and previews (fake ``aqt``)."""

from __future__ import annotations

import logging
from collections.abc import Iterator
from typing import Any

import pytest

from anki_bully.core.adaptive import TimingHistory
from anki_bully.core.breaks import BreakTimer
from anki_bully.core.common import ReviewPhase
from anki_bully.core.interventions import InterventionMemory
from anki_bully.integration import addon
from anki_bully.integration.addon import SettingsHooks
from anki_bully.integration.previews import PreviewService
from tests.fakes import SHIFT, FakeAnki, FakeCard, FakeTextToSpeech, FakeTrayIcon

MODULE = "anki_bully"


class FakeWindow:
    instances: list[FakeWindow] = []  # noqa: RUF012 (reset per test)

    def __init__(self, parent: Any, hooks: SettingsHooks) -> None:
        self.parent = parent
        self.hooks = hooks
        self.is_open = False
        self.raised = 0
        self.external_changes = 0
        self.previews: PreviewService = hooks.make_previews(self)
        FakeWindow.instances.append(self)

    def show(self) -> None:
        self.is_open = True

    def bring_to_front(self) -> None:
        self.raised += 1

    def close(self) -> None:
        """What the dialog does on Cancel/Esc/close: stop previews, report closing."""
        if self.is_open:
            self.is_open = False
            self.previews.stop()
            self.hooks.on_closed()

    def config_changed_externally(self) -> None:
        self.external_changes += 1

    def save(self, **changes: Any) -> None:
        raw = dict(self.hooks.load_config() or {})
        raw.update(changes)
        self.hooks.save_config(raw)


@pytest.fixture(autouse=True)
def _reset(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(addon, "_next_session_id", 1)
    monkeypatch.setattr(addon, "_history", TimingHistory())
    monkeypatch.setattr(addon, "_breaks", BreakTimer())
    monkeypatch.setattr(addon, "_intervention_memory", InterventionMemory())
    monkeypatch.setattr(addon, "_window_factory", FakeWindow)
    monkeypatch.setattr(FakeWindow, "instances", [])
    yield
    addon.teardown()


@pytest.fixture
def log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG)
    return caplog


def start(monkeypatch: pytest.MonkeyPatch, **config: Any) -> FakeAnki:
    anki = FakeAnki(
        monkeypatch,
        {
            "enabled": True,
            "inactivity_threshold_seconds": 10,
            "from_a_newer_version": "keep me",
            **config,
        },
    )
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)
    return anki


def open_window(anki: FakeAnki) -> FakeWindow:
    anki.bully_menu.action("Settings").trigger()
    return FakeWindow.instances[-1]


# -- Opening ---------------------------------------------------------------------------------


def test_only_one_settings_window_at_a_time(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    first = open_window(anki)
    assert first.is_open
    assert first.parent is anki.mw
    second = open_window(anki)
    assert second is first
    assert first.raised == 1
    first.close()
    third = open_window(anki)
    assert third is not first
    assert len(FakeWindow.instances) == 2


def test_repeated_open_and_close(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    for _ in range(5):
        window = open_window(anki)
        window.close()
        assert addon.settings_window() is None
    assert len(anki.mw.form.menuTools.actions) == 1, "one menu, never duplicated"


def test_addons_config_button_opens_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    opened_json_editor = anki.mw.addonManager.click_config_button(MODULE)
    assert not opened_json_editor
    assert FakeWindow.instances[-1].is_open


def test_shift_config_button_keeps_anki_json_editor(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    anki.modifiers = SHIFT
    assert anki.mw.addonManager.click_config_button(MODULE)
    assert FakeWindow.instances == []


# -- Saving and live apply ------------------------------------------------------------------


def test_saving_without_changes_restarts_nothing(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch)
    anki.move_to_state("review", first_card=FakeCard(1))
    timer = anki.timers.running[0]
    controller = addon.active_controller()
    open_window(anki).save()
    assert "Configuration saved without changes." in log.text
    assert addon.active_controller() is controller
    assert anki.timers.running == [timer]
    assert "ended (reconfigured)" not in log.text


def test_alert_changes_apply_without_restarting_the_session(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch)
    anki.move_to_state("review", first_card=FakeCard(1))
    anki.wait(10)  # incident 1 open, intervention delivered
    controller = addon.active_controller()
    assert controller is not None
    memory_before = addon.intervention_memory().last_intervention_at
    open_window(anki).save(personality="strict", intervention_cooldown_seconds=5, voice_volume=0.2)
    assert addon.active_controller() is controller
    assert controller.tracker.session_id == 1
    assert controller.tracker.incident_open, "detection state untouched"
    assert addon.intervention_memory().last_intervention_at == memory_before
    assert "applied without restarting the review session" in log.text
    assert "ended (reconfigured)" not in log.text
    interventions = controller.interventions
    assert interventions is not None
    assert interventions.engine.personality.value == "strict"


def test_tracking_changes_restart_tracking(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch)
    anki.move_to_state("review", first_card=FakeCard(1))
    open_window(anki).save(focus_loss_grace_seconds=8)
    assert "Review session 1 ended (reconfigured)" in log.text
    assert "Review session 2 started" in log.text
    controller = addon.active_controller()
    assert controller is not None
    assert controller.tracker.focus_grace_seconds == 8


def test_saved_config_keeps_unknown_keys_and_is_json_editor_compatible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    open_window(anki).save(personality="ruthless")
    stored = anki.mw.addonManager.writes[-1]
    assert stored["from_a_newer_version"] == "keep me"
    assert stored["personality"] == "ruthless"
    # The JSON editor round-trips what the dialog wrote.
    anki.mw.addonManager.save_config_in_editor(MODULE, stored)


def test_external_changes_reach_an_open_window_but_own_saves_dont(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    window = open_window(anki)
    window.save(escalation=True)
    assert window.external_changes == 0
    anki.mw.addonManager.save_config_in_editor(
        MODULE, {**(anki.mw.addonManager.config or {}), "personality": "strict"}
    )
    assert window.external_changes == 1


def test_interventions_can_be_disabled_live(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch)
    anki.move_to_state("review", first_card=FakeCard(1))
    open_window(anki).save(interventions_enabled=False)
    anki.wait(30)
    assert anki.tooltips == []
    assert "Distraction incident 1" in log.text


# -- Breaks, cooldown and escalation across saves ----------------------------------------------


@pytest.mark.parametrize("change", [{"personality": "strict"}, {"focus_loss_grace_seconds": 9}])
def test_break_survives_saving_settings(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture, change: dict[str, Any]
) -> None:
    anki = start(monkeypatch)
    anki.move_to_state("review", first_card=FakeCard(1))
    anki.bully_menu.action("Take a 5-minute break").trigger()
    open_window(anki).save(**change)
    anki.wait(60)
    assert "Distraction incident" not in log.text
    assert addon.break_remaining() is not None
    anki.bully_menu.open()
    assert anki.bully_menu.action("End break").enabled


def test_cooldown_and_escalation_survive_saving_settings(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, escalation=True)
    card = FakeCard(1)
    anki.move_to_state("review", first_card=card)
    anki.wait(10)  # incident 1 delivered at t=10
    anki.show_answer(card)
    open_window(anki).save(personality="strict")
    anki.wait(10)  # incident 2 at t=20 waits for the cooldown
    assert "incident 2 waits for the cooldown (20.0 s left)" in log.text
    anki.wait(20)
    assert "(inactivity, strict, escalation level 2, after cooldown; 2 this session)" in log.text


# -- Menu ------------------------------------------------------------------------------------------


def test_enabled_toggle_writes_config_and_keeps_everything_else(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, custom_messages={"any": ["Mine."]})
    window = open_window(anki)
    anki.bully_menu.open()
    toggle = anki.bully_menu.action("Enabled")
    assert toggle.checked
    toggle.trigger()
    stored = anki.mw.addonManager.writes[-1]
    assert stored["enabled"] is False
    assert stored["custom_messages"]["any"] == ["Mine."]
    assert stored["from_a_newer_version"] == "keep me"
    assert addon.active_controller() is None
    assert window.external_changes == 1
    anki.move_to_state("review", first_card=FakeCard(1))
    assert anki.timers.timers == []
    anki.bully_menu.open()
    assert not anki.bully_menu.action("Take a 1-minute break").enabled
    anki.bully_menu.action("Enabled").trigger()
    assert anki.mw.addonManager.writes[-1]["enabled"] is True
    assert addon.active_controller() is not None
    assert "Review session 1 started" in log.text, "resumes when enabled mid-review"


def test_menu_break_status_refreshes_on_open(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    menu = anki.bully_menu
    menu.action("Take a 10-minute break").trigger()
    anki.clock.advance(61)
    menu.open()
    assert menu.action("On a break").text() == "On a break: 8:59 left"
    menu.action("End break").trigger()
    menu.open()
    assert menu.action("No break").text() == "No break in progress"
    assert anki.timers.timers == [], "no timer just to update the menu"


# -- Previews --------------------------------------------------------------------------------


def test_previews_are_isolated_from_live_review_state(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, escalation=True)
    card = FakeCard(1)
    anki.move_to_state("review", first_card=card)
    anki.wait(10)  # incident 1, intervention, cooldown running
    anki.show_answer(card)
    anki.wait(2)
    anki.answer(card)
    controller = addon.active_controller()
    assert controller is not None
    memory = addon.intervention_memory()
    before = (
        memory.last_intervention_at,
        memory.session_incidents,
        memory.session_interventions,
        controller.tracker.reviews_completed,
        controller.tracker.incident_open,
        addon.timing_history().count(ReviewPhase.QUESTION),
        addon.timing_history().count(ReviewPhase.ANSWER),
    )
    distraction_lines = log.text.count("Distraction incident")
    window = open_window(anki)
    if FakeTextToSpeech.instances:
        anki.speech.finish()
    assert window.previews.test_voice("Preview line.", 0.3).ok
    assert window.previews.test_notification("Preview line.").ok
    after = (
        memory.last_intervention_at,
        memory.session_incidents,
        memory.session_interventions,
        controller.tracker.reviews_completed,
        controller.tracker.incident_open,
        addon.timing_history().count(ReviewPhase.QUESTION),
        addon.timing_history().count(ReviewPhase.ANSWER),
    )
    assert after == before
    assert log.text.count("Distraction incident") == distraction_lines
    assert log.text.count("Intervention for") == 1


def test_previews_work_without_a_session_or_with_tracking_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch, enabled=False)
    window = open_window(anki)
    assert window.previews.test_voice("Hello.", 0.5).ok
    assert anki.speech.spoken == ["Hello."]
    assert anki.speech.volume == 0.5
    result = window.previews.test_notification("Hello.")
    assert result.ok
    assert anki.tooltips[-1].parent is window, "shown over the settings window"
    assert anki.tray_messages == [("Anki Bully", "Hello.")]


def test_preview_and_live_voice_share_one_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, voice_interventions=True)
    anki.move_to_state("review", first_card=FakeCard(1))
    anki.wait(10)  # live intervention speaking
    window = open_window(anki)
    result = window.previews.test_voice("Preview.", 0.5)
    assert result.message == "Already speaking. Try again when it finishes."
    assert len(FakeTextToSpeech.instances) == 1


def test_closing_the_window_stops_preview_speech_and_preview_tray_icon(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    window = open_window(anki)
    window.previews.test_voice("Preview.", 0.5)
    window.previews.test_notification("Preview.")
    icon = FakeTrayIcon.instances[0]
    assert anki.speech.playing
    assert icon.visible
    window.close()
    assert not anki.speech.playing
    assert not icon.visible


def test_closing_keeps_a_tray_icon_in_live_use(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, system_notifications=True)
    anki.move_to_state("review", first_card=FakeCard(1))
    window = open_window(anki)
    window.previews.test_notification("Preview.")
    window.close()
    assert FakeTrayIcon.instances[0].visible


def test_teardown_closes_the_window_and_releases_everything(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    window = open_window(anki)
    window.previews.test_voice("Preview.", 0.5)
    window.previews.test_notification("Preview.")
    menu = anki.bully_menu
    engine = anki.speech
    addon.teardown()
    assert not window.is_open
    assert anki.mw.form.menuTools.actions == []
    assert menu.deleted
    assert engine.deleted
    assert FakeTrayIcon.instances[0].deleted
    addon.teardown()  # idempotent


def test_setup_twice_keeps_one_menu_and_closes_the_old_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    window = open_window(anki)
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)
    assert not window.is_open
    assert len(anki.mw.form.menuTools.actions) == 1
