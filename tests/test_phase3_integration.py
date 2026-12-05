"""Phase 3 end to end through the fake ``aqt``: interventions, menu, breaks, speech, tray."""

from __future__ import annotations

import logging
import sys
from collections.abc import Iterator
from typing import Any

import pytest

from anki_bully.core.adaptive import TimingHistory
from anki_bully.core.breaks import BreakTimer
from anki_bully.core.common import ReviewPhase
from anki_bully.core.interventions import InterventionMemory
from anki_bully.integration import addon
from tests.fakes import (
    FakeAnki,
    FakeCard,
    FakeSpeechState,
    FakeTextToSpeech,
    FakeTrayIcon,
)

MODULE = "anki_bully"
SECRET = "Remember the Krebs cycle, Sam."


@pytest.fixture(autouse=True)
def _reset_addon_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(addon, "_next_session_id", 1)
    monkeypatch.setattr(addon, "_history", TimingHistory())
    monkeypatch.setattr(addon, "_breaks", BreakTimer())
    monkeypatch.setattr(addon, "_intervention_memory", InterventionMemory())
    monkeypatch.setattr(addon, "_breaks", BreakTimer())
    yield
    addon.teardown()


@pytest.fixture
def log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG)
    return caplog


def start(monkeypatch: pytest.MonkeyPatch, **config: Any) -> FakeAnki:
    anki = FakeAnki(monkeypatch, {"enabled": True, "inactivity_threshold_seconds": 10, **config})
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)
    return anki


def review(anki: FakeAnki, card_id: int = 1) -> FakeCard:
    card = FakeCard(card_id)
    anki.move_to_state("review", first_card=card)
    return card


def bully_tooltips(anki: FakeAnki) -> list[str]:
    return [t.html for t in anki.tooltips]


# -- In-app interventions -----------------------------------------------------------------


def test_inactivity_shows_one_escaped_in_app_notice(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(
        monkeypatch, custom_messages={"inactivity": ["<b>Mine</b> & yours"]}, personality="custom"
    )
    review(anki)
    anki.wait(10)
    assert len(anki.tooltips) == 1
    tip = anki.tooltips[0]
    assert tip.parent is anki.mw, "anchored to the main window, not a dialog"
    assert tip.period == 7000
    assert tip.html == "<b>Anki Bully</b><br>&lt;b&gt;Mine&lt;/b&gt; &amp; yours"
    anki.wait(120)
    assert len(anki.tooltips) == 1, "one incident, one notice"


def test_focus_loss_is_shown_when_returning_to_anki(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    review(anki)
    anki.wait(2)
    anki.switch_away()
    anki.wait(30)  # focus loss at 5 s, then inactivity in the same incident
    assert anki.tooltips == []
    anki.come_back()
    assert len(anki.tooltips) == 1
    assert "While you were away: " in anki.tooltips[0].html


def test_overlapping_detectors_trigger_one_intervention(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, intervention_cooldown_seconds=0)
    review(anki)
    anki.switch_away()
    anki.wait(60)  # focus loss at 5 s, inactivity at 10 s: one incident
    assert log.text.count("Intervention for distraction incident") == 1
    assert "(continued): inactivity" in log.text
    anki.come_back()  # resolves the incident and starts a new idle period
    anki.wait(9)
    assert log.text.count("Intervention for distraction incident") == 1


def test_cooldown_suppresses_a_quick_second_incident(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, intervention_cooldown_seconds=15)
    card = review(anki)
    anki.wait(10)  # incident 1 at t=10
    anki.show_answer(card)  # activity closes it
    anki.wait(10)  # incident 2 at t=20: within 15 s
    assert len(anki.tooltips) == 1
    assert "incident 2 waits for the cooldown" in log.text
    anki.answer(card)  # resolves incident 2 before the cooldown ends
    anki.show_question(FakeCard(2))
    anki.wait(10)  # incident 3 at t=30: 20 s after the intervention
    assert "incident 2 ended before the cooldown did" in log.text
    assert len(anki.tooltips) == 2


def test_escalation_counts_incidents_in_the_session(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, escalation=True, intervention_cooldown_seconds=0)
    for i in range(1, 4):
        card = FakeCard(i)
        if i == 1:
            anki.move_to_state("review", first_card=card)
        else:
            anki.show_question(card)
        anki.wait(10)
        anki.show_answer(card)
        anki.answer(card)
    assert len(anki.tooltips) == 3
    assert "2" in anki.tooltips[1].html
    assert "3" in anki.tooltips[2].html
    anki.move_to_state("overview")
    anki.move_to_state("review", first_card=FakeCard(9))
    anki.wait(10)
    assert "this session" not in anki.tooltips[3].html, "escalation resets per session"


def test_interventions_disabled_is_detection_only(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, interventions_enabled=False, voice_interventions=True)
    review(anki)
    anki.wait(60)
    anki.switch_away()
    anki.wait(60)
    anki.come_back()
    assert anki.tooltips == []
    assert FakeTextToSpeech.instances == []
    assert "Distraction incident 1" in log.text
    assert "Interventions disabled by configuration" in log.text
    assert anki.bully_menu.title == "Anki Bully", "breaks still available"


def test_master_switch_off_keeps_only_settings_and_enable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Phase 4: the menu stays so the add-on can be switched back on."""
    anki = start(monkeypatch, enabled=False)
    review(anki)
    anki.wait(60)
    assert anki.tooltips == []
    assert anki.timers.timers == []
    menu = anki.bully_menu
    menu.open()
    assert not menu.action("Enabled").checked
    assert menu.action("Anki Bully is turned off").text() == "Anki Bully is turned off"
    for minutes in (1, 5, 10):
        assert not menu.action(f"Take a {minutes}-minute break").enabled
    assert not menu.action("End break").enabled
    assert menu.action("Settings").enabled


def test_tooltip_failure_does_not_break_reviewing(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch)
    anki.tooltip_error = RuntimeError("Qt said no")
    card = review(anki)
    anki.wait(10)
    anki.show_answer(card)
    anki.answer(card)
    anki.move_to_state("overview")
    assert "In-app notification failed (RuntimeError)." in log.text
    assert "1 review(s)" in log.text


def test_custom_message_text_never_reaches_the_log(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(
        monkeypatch,
        personality="custom",
        custom_messages={"any": [SECRET], "focus_loss": [SECRET + "!"]},
        voice_interventions=True,
        system_notifications=True,
        intervention_cooldown_seconds=0,
    )
    card = review(anki)
    anki.wait(10)
    anki.speech.finish()
    anki.show_answer(card)
    anki.switch_away()
    anki.wait(10)
    anki.come_back()
    anki.move_to_state("overview")
    assert anki.speech.spoken
    assert anki.tray_messages
    assert "Krebs" not in log.text
    assert "custom message" in log.text


def test_ruthless_is_logged_as_opt_in(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    start(monkeypatch, personality="ruthless")
    assert "Ruthless personality selected" in log.text
    assert "personality=ruthless" in log.text


# -- Menu and breaks -------------------------------------------------------------------------


def test_menu_has_break_items_and_is_installed_once(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    for _ in range(2):
        anki.mw.addonManager.save_config_in_editor(MODULE, {"enabled": True})
    menu = anki.bully_menu
    assert [a.text() for a in menu.actions] == [
        "Settings…",
        "Focus Report…",
        "Enabled",
        "No break in progress",
        "Take a 1-minute break",
        "Take a 5-minute break",
        "Take a 10-minute break",
        "End break now",
    ]
    assert not menu.action("End break").enabled
    assert not menu.action("No break").enabled, "status line is informational"
    addon.teardown()
    assert anki.mw.form.menuTools.actions == []
    assert menu.deleted


def test_break_suspends_detection_and_resumes_on_expiry(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch)
    review(anki)
    anki.wait(5)
    anki.bully_menu.action("Take a 5-minute break").trigger()
    assert "Break started: 5 minutes" in anki.tooltips[-1].html
    anki.switch_away()
    anki.wait(120)
    anki.come_back()
    anki.wait(60)
    menu = anki.bully_menu
    menu.open()
    end = menu.action("End break")
    assert end.enabled
    assert menu.action("On a break").text() == "On a break: 2:00 left"
    anki.wait(120)
    assert "Distraction incident" not in log.text
    assert "Break over (time is up)" in log.text
    assert "Break over" in anki.tooltips[-1].html
    tooltips = len(anki.tooltips)
    anki.wait(9)
    assert len(anki.tooltips) == tooltips, "a full threshold after the break"
    anki.wait(1)
    assert (
        "Distraction incident 1 in review session 1: inactivity: no review activity "
        "for 10.0 s" in log.text
    )
    menu.open()
    assert not menu.action("End break").enabled


def test_manual_resume(monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture) -> None:
    anki = start(monkeypatch)
    review(anki)
    anki.bully_menu.action("Take a 10-minute break").trigger()
    anki.wait(30)
    anki.bully_menu.open()
    anki.bully_menu.action("End break").trigger()
    assert "Break ended early after 30 s." in log.text
    assert "Break over" in anki.tooltips[-1].html
    anki.wait(10)
    assert "Distraction incident 1" in log.text


def test_break_stops_speech(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, voice_interventions=True)
    review(anki)
    anki.wait(10)
    assert anki.speech.state() is FakeSpeechState.Speaking
    anki.bully_menu.action("Take a 1-minute break").trigger()
    assert anki.speech.state() is FakeSpeechState.Ready


def test_break_started_outside_review_covers_the_next_session(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch)
    anki.bully_menu.action("Take a 1-minute break").trigger()
    anki.clock.advance(20)
    review(anki)
    assert "On a break: distraction detection paused" in log.text
    anki.wait(39)
    assert "Distraction incident" not in log.text
    anki.wait(1)
    assert "Break over (time is up)" in log.text
    anki.wait(10)
    assert "Distraction incident 1" in log.text


def test_expired_break_outside_review_is_collected_at_session_start(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch)
    anki.bully_menu.action("Take a 1-minute break").trigger()
    anki.clock.advance(600)
    review(anki)
    assert "Break over (time is up)" in log.text
    assert "On a break" not in log.text
    anki.wait(10)
    assert "Distraction incident 1" in log.text


def test_reviews_during_a_break_do_not_train_the_adaptive_model(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    review(anki, 100)
    anki.bully_menu.action("Take a 10-minute break").trigger()
    for i in range(5):
        card = FakeCard(i)
        anki.show_question(card)
        anki.wait(3)
        anki.show_answer(card)
        anki.wait(1)
        anki.answer(card)
    history = addon.timing_history()
    assert history.count(ReviewPhase.QUESTION) == history.count(ReviewPhase.ANSWER) == 0


def test_break_survives_a_config_change(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch)
    review(anki)
    anki.bully_menu.action("Take a 5-minute break").trigger()
    anki.wait(10)
    anki.mw.addonManager.save_config_in_editor(
        MODULE, {"enabled": True, "inactivity_threshold_seconds": 10, "personality": "strict"}
    )
    anki.wait(60)
    assert "Distraction incident" not in log.text
    anki.bully_menu.open()
    assert anki.bully_menu.action("End break").enabled


@pytest.mark.parametrize("how", ["profile_close", "disable"])
def test_break_is_cancelled_by_profile_close_or_disabling(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture, how: str
) -> None:
    anki = start(monkeypatch)
    review(anki)
    anki.bully_menu.action("Take a 10-minute break").trigger()
    if how == "profile_close":
        anki.close_profile()
        assert "Break cancelled (profile closed)." in log.text
        anki.move_to_state("deckBrowser")
    else:
        anki.mw.addonManager.save_config_in_editor(MODULE, {"enabled": False})
        anki.mw.addonManager.save_config_in_editor(
            MODULE, {"enabled": True, "inactivity_threshold_seconds": 10}
        )
    assert not addon.break_timer().is_set()
    review(anki, 2)
    anki.wait(10)
    assert "Distraction incident 1 in review session 2" in log.text


# -- Speech ---------------------------------------------------------------------------------


def test_voice_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    review(anki)
    anki.wait(10)
    assert FakeTextToSpeech.instances == []


def test_voice_speaks_at_the_configured_volume(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, voice_interventions=True, voice_volume=0.25)
    assert len(FakeTextToSpeech.instances) == 1, "engine prepared at setup"
    review(anki)
    anki.wait(10)
    speech = anki.speech
    assert speech.volume == 0.25
    assert len(speech.spoken) == 1
    assert speech.spoken[0] in anki.tooltips[0].html.replace("&#x27;", "'")
    assert "Speech engine ready (fake)." in log.text


def test_voice_never_overlaps_and_stops_at_session_end(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, voice_interventions=True, intervention_cooldown_seconds=0)
    card = review(anki)
    anki.wait(10)
    anki.show_answer(card)
    anki.wait(10)  # second incident while the first is still "speaking"
    assert len(anki.speech.spoken) == 1
    assert "voice skipped (already speaking)" in log.text
    anki.move_to_state("overview")
    assert anki.speech.stop_calls >= 1
    assert anki.speech.state() is FakeSpeechState.Ready


def test_voice_skipped_during_card_audio(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, voice_interventions=True, focus_loss_grace_seconds=3)
    review(anki)
    anki.start_audio()
    anki.switch_away()
    anki.wait(5)
    assert anki.speech.spoken == []
    assert "voice skipped (card audio playing)" in log.text


@pytest.mark.parametrize("failure", ["missing_module", "init_raises", "error_state"])
def test_unavailable_speech_is_graceful(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture, failure: str
) -> None:
    anki = FakeAnki(
        monkeypatch,
        {"enabled": True, "inactivity_threshold_seconds": 10, "voice_interventions": True},
    )
    if failure == "missing_module":
        monkeypatch.setitem(sys.modules, "PyQt6.QtTextToSpeech", None)
    elif failure == "init_raises":
        monkeypatch.setattr(FakeTextToSpeech, "fail_on_init", True)
    else:
        monkeypatch.setattr(FakeTextToSpeech, "init_state", FakeSpeechState.Error)
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)
    review(anki)
    anki.wait(10)
    assert len(anki.tooltips) == 1
    assert log.text.count("Voice unavailable") == 1
    assert "voice unavailable" in log.text


def test_teardown_releases_the_speech_engine(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, voice_interventions=True)
    review(anki)
    anki.wait(10)
    engine = anki.speech
    addon.teardown()
    assert engine.deleted
    assert engine.state() is FakeSpeechState.Ready


# -- System notifications ----------------------------------------------------------------------


def test_system_notification_while_in_background(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, system_notifications=True)
    review(anki)
    anki.switch_away()
    anki.wait(5)
    assert len(anki.tray_messages) == 1
    assert anki.tray_messages[0][0] == "Anki Bully"
    icon = FakeTrayIcon.instances[0]
    assert icon.visible
    anki.come_back()
    assert anki.tooltips == [], "delivered already, nothing held"
    anki.move_to_state("overview")
    assert not icon.visible, "tray icon only while reviewing"
    addon.teardown()
    assert icon.deleted


def test_no_tray_icon_unless_a_notification_is_needed(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, system_notifications=True)
    review(anki)
    anki.wait(10)  # inactivity with Anki in front: in-app only
    assert FakeTrayIcon.instances == []
    assert len(anki.tooltips) == 1


@pytest.mark.parametrize("problem", ["no_tray", "no_messages", "raises"])
def test_system_notification_fallback(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture, problem: str
) -> None:
    anki = start(monkeypatch, system_notifications=True)
    if problem == "no_tray":
        monkeypatch.setattr(FakeTrayIcon, "tray_available", False)
    elif problem == "no_messages":
        monkeypatch.setattr(FakeTrayIcon, "supports_messages", False)
    elif problem == "raises":
        monkeypatch.setattr(FakeTrayIcon, "fail_on_show_message", True)
    review(anki)
    anki.switch_away()
    anki.wait(5)
    anki.come_back()
    assert anki.tray_messages == []
    assert len(anki.tooltips) == 1
    assert "While you were away" in anki.tooltips[0].html
