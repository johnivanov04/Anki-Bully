"""Phase 3.1 regressions end to end: cooldown recovery, reminders, re-arming, speech, config."""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest

from anki_bully.core.adaptive import TimingHistory
from anki_bully.core.breaks import BreakTimer
from anki_bully.core.interventions import InterventionMemory
from anki_bully.integration import addon
from anki_bully.integration.delivery import QtSpeaker, estimate_speech_seconds
from tests.fakes import FakeAnki, FakeClock, FakeSpeechState, FakeTextToSpeech
from tests.test_phase3_integration import MODULE, review, start


@pytest.fixture(autouse=True)
def _reset_addon_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(addon, "_next_session_id", 1)
    monkeypatch.setattr(addon, "_history", TimingHistory())
    monkeypatch.setattr(addon, "_breaks", BreakTimer())
    monkeypatch.setattr(addon, "_intervention_memory", InterventionMemory())
    yield
    addon.teardown()


@pytest.fixture
def log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG)
    return caplog


BASE = {
    "personality": "ruthless",
    "voice_interventions": True,
    "system_notifications": True,
}


def interventions(log: pytest.LogCaptureFixture) -> list[str]:
    return [
        r.getMessage()
        for r in log.records
        if r.getMessage().startswith("Intervention for distraction incident")
        and "waits" not in r.getMessage()
    ]


def away_for(anki: FakeAnki, seconds: int) -> None:
    anki.switch_away()
    anki.wait(seconds)
    anki.come_back()


def speech_done(anki: FakeAnki) -> None:
    if FakeTextToSpeech.instances and anki.speech.playing:
        anki.speech.finish()


# -- 1. Cooldown recovery ------------------------------------------------------------------


def test_manual_testing_scenario(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    """17:25:48 inactivity intervention; 17:26:04 focus loss with 14 s of cooldown
    left; inactivity joins at 17:26:07; the user stays away for 42 s, returns, and
    keeps switching away without grading. Phase 3 delivered nothing after 17:25:48."""
    anki = start(monkeypatch, **BASE)
    card = review(anki)
    anki.wait(10)  # t=10 (17:25:48): inactivity → intervention (in Anki)
    speech_done(anki)
    anki.wait(8)
    anki.show_answer(card)  # t=18: activity resolves incident 1
    anki.wait(3)
    anki.switch_away()  # t=21
    anki.wait(5)  # t=26 (17:26:04): focus loss, 14 s of cooldown left
    assert "incident 2 waits for the cooldown (14.0 s left)" in log.text
    anki.wait(3)  # t=29 (17:26:07): inactivity joins incident 2
    assert "incident 2 in review session 1 (continued): inactivity" in log.text
    assert len(interventions(log)) == 1
    anki.wait(11)  # t=40 (17:26:18): cooldown over, still away
    delivered = interventions(log)
    assert len(delivered) == 2
    assert "(focus_loss, ruthless, escalation level 1, after cooldown" in delivered[1]
    assert "system notification, voice" in delivered[1]
    assert len(anki.tray_messages) == 1
    speech_done(anki)
    anki.wait(12)  # t=52: still away; no reminders by default
    assert len(interventions(log)) == 2
    anki.come_back()  # t=52 (17:26:46): resolves incident 2
    anki.wait(5)
    anki.switch_away()  # t=57: leaves again without grading a card
    anki.wait(5)  # t=62: focus loss is incident 3 (not "continued"); cooldown until t=70
    assert "Distraction incident 3 in review session 1: focus loss" in log.text
    anki.wait(9)
    delivered = interventions(log)
    assert len(delivered) == 3, "leaving again is eligible after the grace period"
    assert "incident 3" in delivered[2]
    assert "after cooldown" in delivered[2]


def test_distraction_resolving_before_cooldown_expiry_is_never_delivered(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, **BASE, inactivity_threshold_seconds=60)
    review(anki)
    away_for(anki, 6)  # incident 1: intervention at t=5 (system notification)
    speech_done(anki)
    anki.wait(4)
    away_for(anki, 8)  # incident 2 at t=15 waits; back at t=18 resolves it
    anki.wait(40)  # the cooldown ends at t=35 while the user is reviewing again
    texts = interventions(log)
    assert len(texts) == 1
    assert "incident 2 ended before the cooldown did" in log.text
    assert len(anki.tray_messages) == 1


def test_continuous_distraction_beyond_cooldown_is_delivered_once(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, **BASE, inactivity_threshold_seconds=60)
    review(anki)
    away_for(anki, 6)  # incident 1 at t=5
    speech_done(anki)
    anki.wait(2)
    anki.switch_away()  # incident 2 at t=13 waits 22 s
    anki.wait(300)
    texts = interventions(log)
    assert len(texts) == 2, "delivered once at t=35; no reminders by default"
    assert "incident 2" in texts[1]
    assert len(anki.tray_messages) == 2


# -- 2. Persistent reminders ---------------------------------------------------------------


@pytest.mark.parametrize("enabled", [False, True])
def test_persistent_reminders(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture, enabled: bool
) -> None:
    anki = start(monkeypatch, **BASE, persistent_reminders=enabled)
    review(anki)
    anki.switch_away()
    for _ in range(96):
        anki.wait(1)
        speech_done(anki)
    expected = 4 if enabled else 1  # at 5 s, then 35, 65, 95 s
    assert len(anki.tray_messages) == expected
    assert len(anki.speech.spoken) == expected
    assert len(interventions(log)) == expected
    anki.come_back()  # t=96: resolves; new idle period
    for _ in range(60):
        anki.wait(1)
        speech_done(anki)
    # Idle in Anki: inactivity incident 2 at t=106. Without reminders it's
    # delivered at once (last intervention t=5); with them it waits for the
    # cooldown (last t=95) until t=125, then gets its own reminder at t=155.
    assert len(interventions(log)) == expected + (2 if enabled else 1)
    assert "reminder" not in " ".join(interventions(log)[expected:]).split("incident 2")[0]


def test_reminder_counts_stay_apart_from_incident_counts(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, **BASE, persistent_reminders=True, escalation=True)
    review(anki)
    anki.switch_away()
    for _ in range(66):
        anki.wait(1)
        speech_done(anki)
    texts = interventions(log)
    assert [t.count("escalation level 1") for t in texts] == [1, 1, 1]
    assert "reminder 2; 3 this session" in texts[-1]
    anki.come_back()
    anki.move_to_state("overview")
    assert "1 distraction incident(s)" in log.text


@pytest.mark.parametrize("stop", ["break", "session_end", "disable_interventions", "resolve"])
def test_reminders_stop(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture, stop: str
) -> None:
    anki = start(monkeypatch, **BASE, persistent_reminders=True)
    card = review(anki)
    anki.wait(10)  # first intervention, in Anki
    count = len(interventions(log))
    if stop == "break":
        anki.bully_menu.action("Take a 5-minute break").trigger()
    elif stop == "session_end":
        anki.move_to_state("overview")
    elif stop == "disable_interventions":
        anki.mw.addonManager.save_config_in_editor(
            MODULE,
            {
                "enabled": True,
                "inactivity_threshold_seconds": 10,
                **BASE,
                "persistent_reminders": True,
                "interventions_enabled": False,
            },
        )
    else:
        anki.show_answer(card)
    if stop != "resolve":
        assert not anki.speech.playing, "speech is cancelled too"
    anki.wait(25)  # past the reminder time, but the old distraction is over
    assert len(interventions(log)) == count


# -- 3. Focus-loss re-arming ---------------------------------------------------------------


def test_repeated_app_switching_without_grading(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, **BASE, inactivity_threshold_seconds=60)
    review(anki)
    for _ in range(4):
        away_for(anki, 31)
        speech_done(anki)
        anki.wait(2)
    texts = interventions(log)
    assert [t.split(" in review")[0][-1] for t in texts] == ["1", "2", "3", "4"]
    assert all("focus_loss" in t for t in texts)
    assert "Distraction incident 4 in review session 1: focus loss" in log.text


def test_quick_back_and_forth_within_cooldown_waits_then_delivers(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, **BASE, inactivity_threshold_seconds=60)
    review(anki)
    away_for(anki, 6)  # incident 1 → intervention at t=5
    speech_done(anki)
    away_for(anki, 6)  # incident 2 at t=11 waits; resolved on return
    anki.switch_away()
    anki.wait(40)  # incident 3 waits, still away when the cooldown ends at t=35
    texts = interventions(log)
    assert len(texts) == 2
    assert "incident 3" in texts[1]
    assert "after cooldown" in texts[1]
    assert "incident 2 ended before the cooldown did" in log.text


def test_inactivity_after_return_is_evaluated_on_its_own(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, **BASE, intervention_cooldown_seconds=0)
    review(anki)
    away_for(anki, 30)  # one incident: focus loss + inactivity
    speech_done(anki)
    anki.wait(9)
    assert len(interventions(log)) == 1, "returning is never punished at once"
    anki.wait(1)
    texts = interventions(log)
    assert len(texts) == 2
    assert "(inactivity," in texts[1]


# -- 4. Speech reliability -----------------------------------------------------------------

LONG = " ".join(["word"] * 35)  # ~35 words: estimated 18.5 s


@pytest.mark.parametrize("reports_state", [True, False])
def test_long_speech_never_overlaps(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture, reports_state: bool
) -> None:
    anki = start(
        monkeypatch,
        **{
            **BASE,
            "personality": "custom",
            "custom_messages": {"any": [LONG]},
            "persistent_reminders": True,
            "reminder_interval_seconds": 10,
            "intervention_cooldown_seconds": 10,
        },
    )
    monkeypatch.setattr(FakeTextToSpeech, "reports_state", reports_state)
    review(anki)
    anki.switch_away()
    anki.wait(5)  # first intervention: starts speaking (the fake fails on overlap)
    anki.wait(10)  # reminder at 15 s while still playing
    assert len(anki.speech.spoken) == 1
    assert "voice skipped (already speaking)" in log.text
    anki.wait(3)
    anki.speech.finish()  # playback really ends at 18 s
    anki.wait(7)  # reminder at 25 s
    if reports_state:
        assert len(anki.speech.spoken) == 2, "completion signal frees the engine"
    else:
        assert len(anki.speech.spoken) == 2, "estimate (18.5 s) frees it without a signal"


def test_unreliable_state_uses_the_conservative_estimate(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(
        monkeypatch,
        **{
            **BASE,
            "personality": "custom",
            "custom_messages": {"any": [LONG]},
            "persistent_reminders": True,
            "reminder_interval_seconds": 10,
            "intervention_cooldown_seconds": 10,
        },
    )
    monkeypatch.setattr(FakeTextToSpeech, "reports_state", False)
    review(anki)
    anki.switch_away()
    anki.wait(5)
    anki.speech.finish()  # finished quickly, but the engine never says so
    anki.wait(10)  # reminder at 15 s: estimate (18.5 s) still running
    assert len(anki.speech.spoken) == 1
    anki.wait(10)  # reminder at 25 s
    assert len(anki.speech.spoken) == 2


def test_speech_is_cancelled_by_break_and_session_end(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, **BASE, intervention_cooldown_seconds=0)
    review(anki)
    anki.switch_away()
    anki.wait(5)
    assert anki.speech.playing
    anki.come_back()
    anki.bully_menu.action("Take a 1-minute break").trigger()
    assert not anki.speech.playing
    anki.bully_menu.open()
    anki.bully_menu.action("End break").trigger()
    anki.switch_away()
    anki.wait(5)
    assert anki.speech.playing
    anki.come_back()
    anki.move_to_state("overview")
    assert not anki.speech.playing


# -- 5. Configuration state preservation ---------------------------------------------------


@pytest.mark.parametrize("change_tracking", [False, True])
def test_config_save_during_cooldown_keeps_cooldown_and_escalation(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture, change_tracking: bool
) -> None:
    """Phase 3.1 carry-over, and since Phase 4 an in-place apply when tracking settings
    don't change (no session restart at all)."""
    anki = start(monkeypatch, **BASE, escalation=True, inactivity_threshold_seconds=60)
    review(anki)
    away_for(anki, 6)  # incident 1 → intervention at t=5
    speech_done(anki)
    anki.wait(4)  # t=10
    anki.mw.addonManager.save_config_in_editor(
        MODULE,
        {
            "enabled": True,
            "inactivity_threshold_seconds": 61 if change_tracking else 60,
            **BASE,
            "personality": "strict",
            "escalation": True,
            "intervention_cooldown_seconds": 20,
            "voice_volume": 0.3,
        },
    )
    restarted = "Review session 1 ended (reconfigured)" in log.text
    assert restarted is change_tracking
    assert ("applied without restarting the review session" in log.text) is not change_tracking
    assert len(interventions(log)) == 1, "saving the config delivers nothing"
    anki.switch_away()
    anki.wait(5)  # t=15: the next incident waits for the *preserved* cooldown
    assert "waits for the cooldown (10.0 s left)" in log.text
    anki.wait(10)  # t=25: 20 s (new duration) after the t=5 intervention
    texts = interventions(log)
    assert len(texts) == 2
    assert "(focus_loss, strict, escalation level 2, after cooldown; 2 this session)" in texts[1]
    session = 2 if change_tracking else 1
    assert f"in review session {session} " in texts[1]
    anki.speech.finish()
    anki.wait(1)
    assert anki.speech.volume == 0.3


@pytest.mark.parametrize("how", ["profile_switch", "disable_addon"])
def test_profile_switch_and_disabling_reset_intervention_state(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture, how: str
) -> None:
    anki = start(monkeypatch, **BASE, escalation=True, inactivity_threshold_seconds=60)
    review(anki)
    away_for(anki, 6)
    speech_done(anki)
    if how == "profile_switch":
        anki.close_profile()
        anki.move_to_state("deckBrowser")
    else:
        anki.mw.addonManager.save_config_in_editor(MODULE, {"enabled": False})
        anki.mw.addonManager.save_config_in_editor(
            MODULE,
            {"enabled": True, "inactivity_threshold_seconds": 60, **BASE, "escalation": True},
        )
    assert addon.intervention_memory().last_intervention_at is None
    review(anki, 2)
    away_for(anki, 6)  # no cooldown left over, and escalation starts again
    texts = interventions(log)
    assert len(texts) == 2
    assert "escalation level 1; 1 this session" in texts[1]


def test_waiting_intervention_is_dropped_by_break(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, **BASE)
    review(anki)
    away_for(anki, 6)  # incident 1 at t=5; back at t=6 (new idle period)
    speech_done(anki)
    anki.wait(14)  # inactivity incident 2 at t=16 waits for the cooldown
    assert "incident 2 waits for the cooldown" in log.text
    anki.bully_menu.action("Take a 5-minute break").trigger()
    anki.switch_away()
    anki.wait(60)
    assert len(interventions(log)) == 1
    assert "incident 2 ended before the cooldown did" in log.text


def test_teardown_with_a_waiting_intervention_is_clean(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO)
    anki = start(monkeypatch, **BASE)
    review(anki)
    anki.wait(10)
    anki.switch_away()
    anki.wait(5)
    engine = anki.speech
    addon.teardown()
    assert engine.deleted
    assert not engine.playing
    assert anki.timers.running == []


# -- Speech busy-guard as a unit --------------------------------------------------------------


def make_speaker(
    monkeypatch: pytest.MonkeyPatch, *, reports_state: bool = True
) -> tuple[QtSpeaker, FakeClock]:
    FakeAnki(monkeypatch, {"enabled": True})  # installs the fake QtTextToSpeech
    monkeypatch.setattr(FakeTextToSpeech, "reports_state", reports_state)
    clock = FakeClock()
    return QtSpeaker(None, 0.5, logging.getLogger("test.speaker"), clock), clock


@pytest.mark.parametrize(
    ("words", "seconds"), [(0, 2.0), (1, 2.0), (10, 6.0), (35, 18.5), (500, 60.0)]
)
def test_speech_estimate_is_conservative_and_bounded(words: int, seconds: float) -> None:
    assert estimate_speech_seconds(" ".join(["w"] * words)) == seconds


def test_estimate_is_slower_than_measured_macos_speech() -> None:
    """Measured: a 16-word sentence took 5.2 s on macOS (darwin engine)."""
    measured = 5.2
    assert estimate_speech_seconds(" ".join(["w"] * 16)) > measured


def test_speaker_busy_until_completion_signal(monkeypatch: pytest.MonkeyPatch) -> None:
    speaker, clock = make_speaker(monkeypatch)
    assert speaker.speak("one two three")
    engine = FakeTextToSpeech.instances[-1]
    assert speaker.is_speaking()
    assert not speaker.speak("again"), "never starts while busy"
    clock.advance(1)
    engine.finish()  # stateChanged(Ready) after Speaking
    assert not speaker.is_speaking(), "completion signal ends it before the estimate"
    assert speaker.speak("next")


def test_speaker_busy_until_estimate_without_signals(monkeypatch: pytest.MonkeyPatch) -> None:
    speaker, clock = make_speaker(monkeypatch, reports_state=False)
    text = " ".join(["w"] * 10)  # estimate 6 s
    assert speaker.speak(text)
    engine = FakeTextToSpeech.instances[-1]
    assert engine.state() is FakeSpeechState.Ready, "like say() returning before Speaking"
    assert speaker.is_speaking()
    engine.finish()
    clock.advance(5.9)
    assert speaker.is_speaking()
    clock.advance(0.1)
    assert not speaker.is_speaking()
    assert speaker.speak("next")


def test_ready_before_speaking_does_not_end_the_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    """A stray Ready (e.g. the engine settling) mustn't clear a just-started utterance."""
    speaker, _clock = make_speaker(monkeypatch, reports_state=False)
    speaker.speak("one two three four")
    engine = FakeTextToSpeech.instances[-1]
    engine.stateChanged.emit(FakeSpeechState.Ready)
    assert speaker.is_speaking()


def test_stop_and_shutdown_clear_the_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    speaker, _clock = make_speaker(monkeypatch, reports_state=False)
    speaker.speak("one two three")
    speaker.stop()
    assert not speaker.is_speaking()
    assert speaker.speak("again")
    speaker.shutdown()
    assert not speaker.is_speaking()
    assert FakeTextToSpeech.instances[0].deleted
