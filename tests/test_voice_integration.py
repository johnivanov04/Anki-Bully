"""Natural voice through the whole add-on (fake ``aqt``, fake playback, synthetic clips)."""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from anki_bully.core.adaptive import TimingHistory
from anki_bully.core.breaks import BreakTimer
from anki_bully.core.config import AddonConfig, config_to_raw, parse_config
from anki_bully.core.distraction import DistractionKind
from anki_bully.core.interventions import InterventionMemory
from anki_bully.core.messages import ESCALATION_LINES, MESSAGES, Personality
from anki_bully.core.voice import VoiceType, library_lines
from anki_bully.integration import addon
from tests import fakes
from tests.fakes import FakeAnki, FakeCard, FakeClipPlayer, FakeTextToSpeech
from tests.voice_fixtures import install_voice

MODULE = "anki_bully"
SECRET = "Remember the Krebs cycle, Sam."
F = Personality.FRIENDLY
ALL_FRIENDLY_INACTIVITY = tuple((F, t) for t in MESSAGES[F][DistractionKind.INACTIVITY])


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


def voice_folder() -> Path:
    assert fakes.TEST_ADDONS_ROOT is not None
    return fakes.TEST_ADDONS_ROOT / MODULE / "voices" / "natural"


def start(
    monkeypatch: pytest.MonkeyPatch,
    *,
    lines: tuple[tuple[Personality, str], ...] | None = ALL_FRIENDLY_INACTIVITY,
    **config: Any,
) -> FakeAnki:
    anki = FakeAnki(
        monkeypatch,
        {
            "enabled": True,
            "inactivity_threshold_seconds": 10,
            "voice_interventions": True,
            "voice_type": "natural",
            **config,
        },
    )
    if lines is not None:
        install_voice(voice_folder(), lines)
    factory = fakes.make_player_factory(_tts_playing)

    def make_player(_parent: Any, on_finished: Callable[[], None], on_error: Any) -> Any:
        return factory(on_finished, on_error)

    monkeypatch.setattr(addon, "QtClipPlayer", make_player)
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)
    return anki


def _tts_playing() -> bool:
    return bool(FakeTextToSpeech.instances) and FakeTextToSpeech.instances[-1].playing


def player() -> FakeClipPlayer:
    assert FakeClipPlayer.instances, "no player was created"
    return FakeClipPlayer.instances[-1]


def review(anki: FakeAnki) -> FakeCard:
    card = FakeCard(1)
    anki.move_to_state("review", first_card=card)
    return card


# -- Configuration and upgrades -------------------------------------------------------------------


def test_upgrading_never_changes_voice_preferences() -> None:
    """A config saved by 0.3.0 has no voice_type: it keeps the system voice, and voice
    alerts stay exactly as they were (off by default)."""
    old_default = {k: v for k, v in config_to_raw(AddonConfig()).items() if k != "voice_type"}
    assert parse_config(old_default).config.voice_type is VoiceType.SYSTEM
    assert parse_config(old_default).config.voice_interventions is False
    spoken = {**old_default, "voice_interventions": True, "voice_volume": 0.4}
    config = parse_config(spoken).config
    assert (config.voice_interventions, config.voice_volume) == (True, 0.4)
    assert config.voice_type is VoiceType.SYSTEM
    assert AddonConfig().voice_interventions is False


@pytest.mark.parametrize("value", ["robot", 3, None, ["natural"]])
def test_an_invalid_voice_type_falls_back_with_a_warning(value: object) -> None:
    result = parse_config({"voice_type": value})
    assert result.config.voice_type is VoiceType.SYSTEM
    assert any("voice_type" in w for w in result.warnings)


def test_voice_type_accepts_any_case() -> None:
    assert parse_config({"voice_type": " Natural "}).config.voice_type is VoiceType.NATURAL


# -- Live interventions ---------------------------------------------------------------------------


def test_an_intervention_plays_its_recording(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, voice_volume=0.4)
    review(anki)
    anki.wait(10)
    assert len(anki.tooltips) == 1, "the notice is shown as always"
    assert len(player().played) == 1
    assert player().played[0][1] == 0.4
    assert not FakeTextToSpeech.instances or anki.speech.spoken == []
    for _tone, text in ALL_FRIENDLY_INACTIVITY:
        assert text not in log.text


def test_natural_voice_is_inactive_when_voice_alerts_are_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch, voice_interventions=False)
    review(anki)
    anki.wait(10)
    assert FakeClipPlayer.instances == []
    assert FakeTextToSpeech.instances == []


def test_without_recordings_the_system_voice_speaks(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, lines=None)
    review(anki)
    anki.wait(10)
    assert len(anki.speech.spoken) == 1
    assert FakeClipPlayer.instances == []
    assert "Natural voice: not installed; the system voice is used." in log.text


def test_custom_messages_use_the_system_voice(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, personality="custom", custom_messages={"inactivity": [SECRET]})
    review(anki)
    anki.wait(10)
    assert anki.speech.spoken == [SECRET]
    assert FakeClipPlayer.instances == [] or player().played == []


def test_escalation_keeps_its_count_with_recordings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Escalation semantics are unchanged: counted, appended, and spoken in full."""
    escalation = tuple((F, t.format(count=2)) for t in ESCALATION_LINES[F][2])
    anki = start(
        monkeypatch,
        lines=ALL_FRIENDLY_INACTIVITY + escalation,
        escalation=True,
        intervention_cooldown_seconds=0,
    )
    card = review(anki)
    anki.wait(10)
    player().finish()
    anki.answer(card)
    anki.show_question(FakeCard(2))
    anki.wait(10)
    shown = anki.tooltips[-1].html.replace("&#x27;", "'")
    assert any(line in shown for _tone, line in escalation), "escalation count unchanged"
    assert len(player().played) == 2, "second incident: main clip"
    player().finish()
    assert len(player().played) == 3, "then its escalation clip"


def test_card_audio_stops_the_recording_and_anki_audio_is_untouched(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    review(anki)
    anki.wait(10)
    assert player().playing is not None
    anki.start_audio()  # av_player_did_begin_playing
    assert player().playing is None
    assert anki.av_player.current_player is not None, "Anki's player is left alone"
    anki.stop_audio()


def test_card_audio_playing_skips_the_voice(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    anki = start(monkeypatch, focus_loss_grace_seconds=3)
    review(anki)
    anki.start_audio()  # card audio means no inactivity; switching away still counts
    anki.switch_away()
    anki.wait(5)
    assert FakeClipPlayer.instances == [] or player().played == []
    assert "voice skipped (card audio playing)" in log.text


def test_a_break_stops_the_recording(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    review(anki)
    anki.wait(10)
    addon.start_break(300)
    assert player().playing is None


def test_leaving_review_and_closing_the_profile_stop_the_recording(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch, intervention_cooldown_seconds=0)
    review(anki)
    anki.wait(10)
    anki.move_to_state("overview")
    assert player().playing is None
    review(anki)
    anki.wait(10)
    assert player().playing is not None
    anki.close_profile()
    assert player().playing is None


def test_saving_settings_during_playback_stops_it_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    review(anki)
    anki.wait(10)
    first = player()
    raw = {**(anki.mw.addonManager.config or {}), "intervention_cooldown_seconds": 45}
    addon.apply_config(raw)  # alert settings only: no session restart
    assert first.playing is None
    raw = {**raw, "voice_type": "system", "intervention_cooldown_seconds": 0}
    addon.apply_config(raw)
    anki.move_to_state("overview")
    review(anki)
    anki.wait(10)
    assert len(anki.speech.spoken) == 1, "the new choice applies to the next message"
    assert len(first.played) == 1


def test_switching_off_the_add_on_stops_the_recording(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    review(anki)
    anki.wait(10)
    addon.set_enabled(False)
    assert player().playing is None


def test_the_card_audio_hook_is_registered_once_and_removed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    anki = start(monkeypatch)
    assert anki.hooks.av_player_did_begin_playing.count() == 1
    mw: Any = anki.mw
    addon.setup(mw, MODULE, clock=anki.clock)  # setup is safe to repeat
    assert anki.hooks.av_player_did_begin_playing.count() == 1
    addon.teardown()
    assert anki.hooks.av_player_did_begin_playing.count() == 0


def test_teardown_releases_the_player(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    review(anki)
    anki.wait(10)
    playing = player()
    addon.teardown()
    assert playing.shut_down
    assert all(t.stopped for t in anki.timers.timers if t.interval_ms > 1000)


def test_an_update_lets_go_of_recording_files(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, intervention_cooldown_seconds=0)
    review(anki)
    anki.wait(10)
    first = player()
    anki.hooks.addon_manager_will_install_addon(anki.mw.addonManager, MODULE)
    assert first.shut_down, "Windows can't replace a file that's open"
    anki.hooks.addon_manager_did_install_addon(anki.mw.addonManager, MODULE)
    anki.move_to_state("overview")
    review(anki)
    anki.wait(10)
    assert player() is not first
    assert len(player().played) == 1


def test_removing_the_add_on_stops_everything(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    review(anki)
    anki.wait(10)
    playing = player()
    anki.hooks.addons_dialog_will_delete_addons(object(), [MODULE])
    assert playing.shut_down
    assert anki.hooks.av_player_did_begin_playing.count() == 0


def test_other_add_ons_updates_are_ignored(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch)
    review(anki)
    anki.wait(10)
    anki.hooks.addon_manager_will_install_addon(anki.mw.addonManager, "12345")
    assert player().playing is not None


# -- Previews -------------------------------------------------------------------------------------


def test_a_natural_preview_plays_a_recorded_sample_without_side_effects(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from anki_bully.core.settings import MessagePreview

    anki = start(monkeypatch, enabled=False, lines=ALL_FRIENDLY_INACTIVITY[3:4])
    previews = addon._make_previews(anki.mw)
    samples = MessagePreview(F).samples(DistractionKind.INACTIVITY, 50)
    result = previews.test_voice(
        samples[0].text, 0.6, voice_type=VoiceType.NATURAL, samples=samples
    )
    assert result.message == "Playing the natural voice at 60% volume."
    assert len(player().played) == 1
    assert player().played[0][1] == 0.6
    assert addon.intervention_memory().session_interventions == 0
    previews.stop()
    assert player().playing is None


def test_a_natural_preview_says_when_it_falls_back(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, enabled=False, lines=None)
    previews = addon._make_previews(anki.mw)
    result = previews.test_voice("Hello.", 0.5, voice_type=VoiceType.NATURAL, samples=[])
    assert result.ok
    assert "natural voice is unavailable (the natural voice isn't installed)" in result.message
    assert anki.speech.spoken == ["Hello."]


def test_status_for_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    anki = start(monkeypatch, enabled=False)
    status = addon._make_previews(anki.mw).natural_voice_status()
    assert status.available
    assert (status.recorded, status.total) == (len(ALL_FRIENDLY_INACTIVITY), len(library_lines()))
