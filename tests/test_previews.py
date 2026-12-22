"""Voice/notification previews and the shared speaker's overlap guarantees."""

from __future__ import annotations

import logging
from collections.abc import Sequence

import pytest

from anki_bully.core.messages import SpokenPart
from anki_bully.core.voice import NaturalVoiceStatus, VoiceType
from anki_bully.integration.delivery import (
    SPEECH_STUCK_GRACE_SECONDS,
    QtSpeaker,
    estimate_speech_seconds,
)
from anki_bully.integration.previews import PREVIEW_TAG, PreviewService
from tests.fakes import (
    FakeAnki,
    FakeClock,
    FakeSpeechState,
    FakeTextToSpeech,
    make_channel,
)

SECRET = "My secret preview line about chemistry."


class FakePreviewSpeaker:
    def __init__(self) -> None:
        self.speaking = False
        self.accept = True
        self.unavailable_reason: str | None = None
        self.calls: list[tuple[str, float | None, str]] = []
        self.voice_types: list[VoiceType | None] = []
        self.spoken_parts: list[tuple[SpokenPart, ...]] = []
        self.stops: list[str | None] = []
        self.fail: Exception | None = None
        self.natural = NaturalVoiceStatus(False, reason="the natural voice isn't installed")
        self.recorded: set[str] = set()
        """Texts of main messages that 'have a recording'."""

    def is_speaking(self) -> bool:
        return self.speaking

    def natural_status(self) -> NaturalVoiceStatus:
        return self.natural

    def has_recording(self, parts: Sequence[SpokenPart]) -> bool:
        return bool(parts) and parts[0].text in self.recorded

    def speak(
        self,
        text: str,
        *,
        parts: Sequence[SpokenPart] = (),
        volume: float | None = None,
        tag: str = "intervention",
        voice_type: VoiceType | None = None,
    ) -> bool:
        if self.fail is not None:
            raise self.fail
        if not self.accept:
            return False
        self.calls.append((text, volume, tag))
        self.voice_types.append(voice_type)
        self.spoken_parts.append(tuple(parts))
        self.speaking = True
        return True

    def stop(self, tag: str | None = None) -> None:
        self.stops.append(tag)


class FakePreviewNotifier:
    def __init__(self) -> None:
        self.is_available = True
        self.result = True
        self.fail: Exception | None = None
        self.sent: list[tuple[str, str]] = []

    def available(self) -> bool:
        return self.is_available

    def notify(self, title: str, text: str) -> bool:
        if self.fail is not None:
            raise self.fail
        self.sent.append((title, text))
        return self.result


class Rig:
    def __init__(self) -> None:
        self.speaker = FakePreviewSpeaker()
        self.notifier = FakePreviewNotifier()
        self.notices: list[str] = []
        self.notice_error: Exception | None = None
        self.audio = False
        self.service = PreviewService(
            speaker=self.speaker,
            notifier=self.notifier,
            show_notice=self._notice,
            audio_playing=lambda: self.audio,
            logger=logging.getLogger("test.previews"),
        )

    def _notice(self, text: str) -> None:
        if self.notice_error is not None:
            raise self.notice_error
        self.notices.append(text)


@pytest.fixture
def log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG)
    return caplog


# -- Voice preview -----------------------------------------------------------------------------


def test_voice_preview_speaks_with_the_draft_volume_and_preview_tag() -> None:
    rig = Rig()
    result = rig.service.test_voice(SECRET, 0.4)
    assert result.ok
    assert result.message == "Speaking a sample at 40% volume."
    assert rig.speaker.calls == [(SECRET, 0.4, PREVIEW_TAG)]


@pytest.mark.parametrize(
    ("setup", "message"),
    [
        ("busy", "Already speaking. Try again when it finishes."),
        ("card_audio", "Card audio is playing. Try again when it ends."),
        ("unavailable", "Voice is unavailable: no engine here."),
        ("refused", "Voice is unavailable: the speech engine didn't accept it."),
        ("raises", "Voice preview failed. See the add-on log."),
    ],
)
def test_voice_preview_failures_are_reported(
    setup: str, message: str, log: pytest.LogCaptureFixture
) -> None:
    rig = Rig()
    if setup == "busy":
        rig.speaker.speaking = True
    elif setup == "card_audio":
        rig.audio = True
    elif setup == "unavailable":
        rig.speaker.accept = False
        rig.speaker.unavailable_reason = "no engine here"
    elif setup == "refused":
        rig.speaker.accept = False
    else:
        rig.speaker.fail = RuntimeError(SECRET)
    result = rig.service.test_voice(SECRET, 0.8)
    assert not result.ok
    assert result.message == message
    assert rig.speaker.calls == []
    assert "chemistry" not in log.text


def test_voice_preview_without_a_speaker() -> None:
    service = PreviewService(
        speaker=None,
        notifier=None,
        show_notice=lambda _t: None,
        audio_playing=lambda: False,
        logger=logging.getLogger("test"),
    )
    assert not service.test_voice("x", 0.5).ok
    service.stop()  # harmless


def test_stop_only_targets_the_preview() -> None:
    rig = Rig()
    rig.service.stop()
    assert rig.speaker.stops == [PREVIEW_TAG]


# -- Notification preview ---------------------------------------------------------------------


def test_notification_preview_shows_both_channels() -> None:
    rig = Rig()
    result = rig.service.test_notification(SECRET)
    assert result.ok
    assert rig.notices == [SECRET]
    assert rig.notifier.sent == [("Anki Bully", SECRET)]
    assert "In-app notice shown." in result.message
    assert "OS notification sent." in result.message


@pytest.mark.parametrize(
    ("setup", "ok", "fragment"),
    [
        ("os_unavailable", True, "OS notifications aren't available on this system."),
        ("os_refused", False, "The OS notification couldn't be shown."),
        ("os_raises", False, "The OS notification failed (see the add-on log)."),
        ("in_app_raises", False, "The in-app notice failed (see the add-on log)."),
    ],
)
def test_notification_preview_failures_are_reported(
    setup: str, ok: bool, fragment: str, log: pytest.LogCaptureFixture
) -> None:
    rig = Rig()
    if setup == "os_unavailable":
        rig.notifier.is_available = False
    elif setup == "os_refused":
        rig.notifier.result = False
    elif setup == "os_raises":
        rig.notifier.fail = RuntimeError(SECRET)
    else:
        rig.notice_error = RuntimeError(SECRET)
    result = rig.service.test_notification(SECRET)
    assert result.ok is ok
    assert fragment in result.message
    assert "chemistry" not in log.text


# -- Shared QtSpeaker: overlap, tags, unconfirmed ends (Phase 4, Part H.1) ---------------------


def make_speaker(
    monkeypatch: pytest.MonkeyPatch, *, reports_state: bool = True
) -> tuple[QtSpeaker, FakeClock]:
    FakeAnki(monkeypatch, {"enabled": True})  # installs the fake QtTextToSpeech
    monkeypatch.setattr(FakeTextToSpeech, "reports_state", reports_state)
    clock = FakeClock()
    return QtSpeaker(None, 0.8, logging.getLogger("test.speaker"), clock), clock


def test_estimate_expiry_stops_the_unconfirmed_utterance_first(
    monkeypatch: pytest.MonkeyPatch, log: pytest.LogCaptureFixture
) -> None:
    """The estimate ran out but the engine never confirmed the end: it may still be
    playing (ground truth below). The speaker must stop it before speaking again."""
    speaker, clock = make_speaker(monkeypatch, reports_state=False)
    text = " ".join(["w"] * 10)
    assert speaker.speak(text)
    engine = FakeTextToSpeech.instances[-1]
    clock.advance(estimate_speech_seconds(text))
    assert engine.playing, "still playing in reality"
    assert not speaker.is_speaking()
    assert speaker.speak("next")  # the fake fails the test if this overlapped
    assert engine.stop_calls == 1
    assert engine.spoken == [text, "next"]
    assert "Speech end not confirmed; stopped it before the next message." in log.text


def test_confirmed_end_needs_no_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    speaker, _clock = make_speaker(monkeypatch)
    speaker.speak("one two")
    engine = FakeTextToSpeech.instances[-1]
    engine.finish()  # stateChanged(Ready) after Speaking
    assert speaker.speak("three")
    assert engine.stop_calls == 0


def test_stuck_engine_is_stopped_after_a_grace_period(monkeypatch: pytest.MonkeyPatch) -> None:
    speaker, clock = make_speaker(monkeypatch)
    text = "one two three"
    speaker.speak(text)
    engine = FakeTextToSpeech.instances[-1]
    assert engine.state() is FakeSpeechState.Speaking
    clock.advance(estimate_speech_seconds(text) + SPEECH_STUCK_GRACE_SECONDS - 0.1)
    assert speaker.is_speaking(), "trusts the engine for a while"
    clock.advance(0.1)
    assert not speaker.is_speaking()
    assert speaker.speak("next")
    assert engine.stop_calls == 1


def test_per_utterance_volume_and_default_volume(monkeypatch: pytest.MonkeyPatch) -> None:
    speaker, _clock = make_speaker(monkeypatch)
    speaker.speak("preview", volume=0.2, tag=PREVIEW_TAG)
    engine = FakeTextToSpeech.instances[-1]
    assert engine.volume == 0.2
    engine.finish()
    speaker.volume = 0.6
    speaker.speak("live")
    assert engine.volume == 0.6


def test_tagged_stop_leaves_other_speech_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    speaker, _clock = make_speaker(monkeypatch)
    speaker.speak("live message")
    engine = FakeTextToSpeech.instances[-1]
    speaker.stop(PREVIEW_TAG)
    assert engine.playing, "closing the settings window doesn't cut live speech"
    speaker.stop()
    assert not engine.playing
    speaker.speak("preview", tag=PREVIEW_TAG)
    speaker.stop(PREVIEW_TAG)
    assert not engine.playing


def test_preview_and_live_speech_never_overlap(monkeypatch: pytest.MonkeyPatch) -> None:
    speaker, _clock = make_speaker(monkeypatch)
    service = PreviewService(
        speaker=make_channel(speaker),
        notifier=None,
        show_notice=lambda _t: None,
        audio_playing=lambda: False,
        logger=logging.getLogger("test"),
    )
    assert speaker.speak("live intervention")
    assert service.test_voice("preview", 0.5).message.startswith("Already speaking")
    FakeTextToSpeech.instances[-1].finish()
    assert service.test_voice("preview", 0.5).ok
    assert not speaker.speak("live intervention"), "and the other way round"


def test_unavailable_reason_is_exposed(monkeypatch: pytest.MonkeyPatch) -> None:
    speaker, _clock = make_speaker(monkeypatch)
    monkeypatch.setattr(FakeTextToSpeech, "fail_on_init", True)
    assert not speaker.speak("x")
    assert speaker.unavailable_reason == "the speech engine failed to load (RuntimeError)"
