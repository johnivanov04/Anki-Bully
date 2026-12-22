"""InterventionDispatcher: channel routing, failures, speech overlap and privacy."""

from __future__ import annotations

import logging
import random
from collections.abc import Sequence

import pytest

from anki_bully.core.distraction import DistractionKind, DistractionState
from anki_bully.core.interventions import InterventionEngine, InterventionSettings
from anki_bully.core.messages import CustomMessages, MessagePicker, Personality, SpokenPart
from anki_bully.integration.interventions import (
    DEFERRED_MAX_AGE_SECONDS,
    DEFERRED_PREFIX,
    IN_APP_DURATION_MS,
    NOTIFICATION_TITLE,
    InterventionDispatcher,
)
from tests.fakes import FakeClock

SECRET = "My secret custom message about chemistry."
CUSTOM = CustomMessages(any_kind=(SECRET,))


class FakeSpeaker:
    def __init__(self) -> None:
        self.spoken: list[str] = []
        self.parts: list[tuple[SpokenPart, ...]] = []
        self.speaking = False
        self.available = True
        self.prepared = 0
        self.stops = 0
        self.shutdowns = 0
        self.fail: Exception | None = None

    def prepare(self) -> None:
        self.prepared += 1

    def is_speaking(self) -> bool:
        return self.speaking

    def speak(self, text: str, *, parts: Sequence[SpokenPart] = ()) -> bool:
        self.parts.append(tuple(parts))
        if self.fail is not None:
            raise self.fail
        if not self.available:
            return False
        assert not self.speaking, "overlapping speech"
        self.spoken.append(text)
        self.speaking = True
        return True

    def stop(self) -> None:
        self.stops += 1
        self.speaking = False

    def shutdown(self) -> None:
        self.shutdowns += 1
        self.speaking = False


class FakeNotifier:
    def __init__(self) -> None:
        self.is_available = True
        self.result = True
        self.fail: Exception | None = None
        self.sent: list[tuple[str, str]] = []
        self.hides = 0
        self.shutdowns = 0

    def available(self) -> bool:
        return self.is_available

    def notify(self, title: str, text: str) -> bool:
        if self.fail is not None:
            raise self.fail
        if self.result:
            self.sent.append((title, text))
        return self.result

    def hide(self) -> None:
        self.hides += 1

    def shutdown(self) -> None:
        self.shutdowns += 1


class Rig:
    def __init__(
        self,
        *,
        personality: Personality = Personality.FRIENDLY,
        custom: CustomMessages | None = None,
        **settings: object,
    ) -> None:
        self.clock = FakeClock()
        self.shown: list[tuple[str, int]] = []
        self.show_error: Exception | None = None
        self.app_active = True
        self.audio = False
        self.speaker = FakeSpeaker()
        self.notifier = FakeNotifier()
        self.logger = logging.getLogger("test.dispatch")
        self.engine = InterventionEngine(
            InterventionSettings(**settings),  # type: ignore[arg-type]
            MessagePicker(personality, custom, random.Random(0)),
            self.clock,
        )
        self.dispatcher = InterventionDispatcher(
            self.engine,
            logger=self.logger,
            clock=self.clock,
            show_in_app=self._show,
            system_notifier=self.notifier,
            speaker=self.speaker,
            is_app_active=lambda: self.app_active,
            audio_playing=lambda: self.audio,
        )

    def _show(self, text: str, duration_ms: int) -> None:
        if self.show_error is not None:
            raise self.show_error
        self.shown.append((text, duration_ms))

    def distraction(
        self,
        incident: int = 1,
        *,
        kind: DistractionKind = DistractionKind.INACTIVITY,
        session: int = 1,
        advance: float = 60,
    ) -> None:
        """One poll tick while ``incident`` is active with ``kind``."""
        self.clock.advance(advance)  # by default, clear of the cooldown
        self.dispatcher.on_tick(DistractionState(session, incident, (kind,)))

    def calm(self, session: int = 1, advance: float = 1) -> None:
        self.clock.advance(advance)
        self.dispatcher.on_tick(DistractionState(session, None, ()))

    def tick(self, seconds: int, incident: int, kind: DistractionKind, session: int = 1) -> None:
        for _ in range(seconds):
            self.distraction(incident, kind=kind, session=session, advance=1)


@pytest.fixture
def caplog_info(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG)
    return caplog


# -- Visual routing ---------------------------------------------------------------------------


def test_in_app_notice_while_anki_is_active(caplog_info: pytest.LogCaptureFixture) -> None:
    rig = Rig()
    rig.distraction()
    assert len(rig.shown) == 1
    assert rig.shown[0][1] == IN_APP_DURATION_MS
    assert rig.notifier.sent == []
    assert "Intervention for distraction incident 1 in review session 1" in caplog_info.text
    assert "(inactivity, friendly, escalation level 1; 1 this session): in-app." in caplog_info.text


def test_continued_incident_shows_nothing() -> None:
    rig = Rig(cooldown_seconds=0)
    rig.distraction(1, kind=DistractionKind.FOCUS_LOSS)
    rig.distraction(1)
    assert len(rig.shown) == 1


def test_cooldown_suppression_is_logged_and_shows_nothing(
    caplog_info: pytest.LogCaptureFixture,
) -> None:
    rig = Rig()
    rig.distraction(1)
    rig.distraction(2, kind=DistractionKind.FOCUS_LOSS, advance=0)
    assert len(rig.shown) == 1
    assert (
        "Intervention for distraction incident 2 waits for the cooldown (30.0 s left); "
        "it will be delivered then if the distraction is still going." in caplog_info.text
    )


def test_in_background_the_message_is_held_until_anki_is_active() -> None:
    rig = Rig()
    rig.app_active = False
    rig.distraction(kind=DistractionKind.FOCUS_LOSS)
    assert rig.shown == []
    assert rig.dispatcher.has_deferred_message
    rig.app_active = True
    rig.dispatcher.on_app_activated(1)
    assert len(rig.shown) == 1
    assert rig.shown[0][0].startswith(DEFERRED_PREFIX)
    rig.dispatcher.on_app_activated(1)
    assert len(rig.shown) == 1, "shown once"


def test_only_the_latest_held_message_is_kept() -> None:
    rig = Rig(cooldown_seconds=0)
    rig.app_active = False
    rig.distraction(1)
    first = rig.dispatcher._deferred
    rig.distraction(2)
    assert rig.dispatcher._deferred is not first
    rig.dispatcher.on_app_activated(1)
    assert len(rig.shown) == 1


def test_held_message_expires() -> None:
    rig = Rig()
    rig.app_active = False
    rig.distraction()
    rig.clock.advance(DEFERRED_MAX_AGE_SECONDS + 1)
    rig.dispatcher.on_app_activated(1)
    assert rig.shown == []


def test_held_message_is_dropped_for_another_session_session_end_or_break() -> None:
    rig = Rig(cooldown_seconds=0)
    rig.app_active = False
    rig.distraction(1, session=1)
    rig.dispatcher.on_app_activated(2)
    rig.distraction(1, session=2)
    rig.dispatcher.on_session_ended()
    rig.dispatcher.on_app_activated(2)
    rig.distraction(1, session=3)
    rig.dispatcher.on_break_started()
    rig.dispatcher.on_app_activated(3)
    assert rig.shown == []


def test_system_notification_in_background_when_enabled() -> None:
    rig = Rig(system_notifications=True)
    rig.app_active = False
    rig.distraction(kind=DistractionKind.FOCUS_LOSS)
    assert len(rig.notifier.sent) == 1
    assert rig.notifier.sent[0][0] == NOTIFICATION_TITLE
    assert not rig.dispatcher.has_deferred_message


def test_system_notifications_never_used_while_anki_is_active() -> None:
    rig = Rig(system_notifications=True)
    rig.distraction()
    assert rig.notifier.sent == []
    assert len(rig.shown) == 1


@pytest.mark.parametrize("failure", ["unavailable", "returns_false", "raises"])
def test_system_notification_failure_falls_back_to_held_message(
    failure: str, caplog_info: pytest.LogCaptureFixture
) -> None:
    rig = Rig(system_notifications=True)
    rig.app_active = False
    if failure == "unavailable":
        rig.notifier.is_available = False
    elif failure == "returns_false":
        rig.notifier.result = False
    else:
        rig.notifier.fail = RuntimeError(SECRET)
    rig.distraction()
    assert rig.notifier.sent == []
    assert rig.dispatcher.has_deferred_message
    if failure == "raises":
        assert "System notification failed (RuntimeError)." in caplog_info.text
    assert SECRET not in caplog_info.text


def test_in_app_failure_is_not_fatal(caplog_info: pytest.LogCaptureFixture) -> None:
    rig = Rig(voice=True)
    rig.show_error = RuntimeError(SECRET)
    rig.distraction()
    assert "In-app notification failed (RuntimeError)." in caplog_info.text
    assert len(rig.speaker.spoken) == 1, "other channels still run"
    assert SECRET not in caplog_info.text


def test_visual_disabled_shows_nothing_anywhere() -> None:
    rig = Rig(visual=False, system_notifications=True)
    rig.distraction()
    rig.app_active = False
    rig.distraction(2)
    rig.dispatcher.on_app_activated(1)
    assert rig.shown == []
    assert rig.notifier.sent == []


def test_disabled_interventions_do_nothing(caplog_info: pytest.LogCaptureFixture) -> None:
    rig = Rig(enabled=False, voice=True, system_notifications=True)
    rig.distraction()
    assert rig.shown == []
    assert rig.speaker.spoken == []
    assert rig.notifier.sent == []
    assert "Intervention" not in caplog_info.text


def test_no_channel_enabled_is_logged() -> None:
    rig = Rig(visual=False)
    with pytest.MonkeyPatch.context() as mp:
        records: list[str] = []
        mp.setattr(rig.logger, "info", lambda msg, *args: records.append(msg % args))
        rig.distraction()
    assert records[-1].endswith(": no delivery channel enabled.")


# -- Speech -------------------------------------------------------------------------------------


def test_voice_is_prepared_only_when_enabled() -> None:
    assert Rig(voice=True).speaker.prepared == 1
    assert Rig().speaker.prepared == 0


def test_speaks_the_same_message_that_is_shown() -> None:
    rig = Rig(voice=True)
    rig.distraction()
    assert rig.speaker.spoken == [rig.shown[0][0]]


def test_speaks_in_the_background_too() -> None:
    rig = Rig(voice=True)
    rig.app_active = False
    rig.distraction(kind=DistractionKind.FOCUS_LOSS)
    assert len(rig.speaker.spoken) == 1


def test_speech_never_overlaps(caplog_info: pytest.LogCaptureFixture) -> None:
    rig = Rig(voice=True, cooldown_seconds=0)
    rig.distraction(1)
    rig.distraction(2)  # still speaking the first
    assert len(rig.speaker.spoken) == 1
    assert "voice skipped (already speaking)" in caplog_info.text
    rig.speaker.speaking = False
    rig.distraction(3)
    assert len(rig.speaker.spoken) == 2


def test_speech_skipped_while_card_audio_plays(caplog_info: pytest.LogCaptureFixture) -> None:
    rig = Rig(voice=True)
    rig.audio = True
    rig.distraction()
    assert rig.speaker.spoken == []
    assert len(rig.shown) == 1
    assert "voice skipped (card audio playing)" in caplog_info.text


def test_unavailable_speech_is_reported_not_fatal(caplog_info: pytest.LogCaptureFixture) -> None:
    rig = Rig(voice=True)
    rig.speaker.available = False
    rig.distraction()
    assert len(rig.shown) == 1
    assert "in-app, voice unavailable." in caplog_info.text


def test_speech_exception_is_not_fatal(caplog_info: pytest.LogCaptureFixture) -> None:
    rig = Rig(voice=True)
    rig.speaker.fail = OSError(SECRET)
    rig.distraction()
    assert "Speech failed (OSError)." in caplog_info.text
    assert len(rig.shown) == 1
    assert SECRET not in caplog_info.text


@pytest.mark.parametrize("trigger", ["session_end", "break", "shutdown"])
def test_speech_is_cancelled(trigger: str) -> None:
    rig = Rig(voice=True)
    rig.distraction()
    assert rig.speaker.speaking
    if trigger == "session_end":
        rig.dispatcher.on_session_ended()
    elif trigger == "break":
        rig.dispatcher.on_break_started()
    else:
        rig.dispatcher.shutdown()
        rig.dispatcher.shutdown()
        assert rig.speaker.shutdowns == 0, "shared engine: stopped, not released"
        assert rig.notifier.hides >= 2
    assert not rig.speaker.speaking


def test_session_end_resets_escalation_and_hides_tray_icon() -> None:
    rig = Rig(escalation=True)
    rig.distraction(1)
    rig.distraction(2)
    assert rig.engine.session_incidents == 2
    rig.dispatcher.on_session_ended()
    assert rig.engine.session_incidents == 0
    assert rig.notifier.hides == 1


def test_cleanup_failures_are_not_fatal(caplog_info: pytest.LogCaptureFixture) -> None:
    rig = Rig(voice=True)

    def boom() -> None:
        raise RuntimeError("engine gone")

    rig.speaker.stop = boom  # type: ignore[method-assign]
    rig.speaker.shutdown = boom  # type: ignore[method-assign]
    rig.dispatcher.on_session_ended()
    rig.dispatcher.on_break_started()
    rig.dispatcher.shutdown()
    assert caplog_info.text.count("(RuntimeError)") == 3


# -- Privacy -----------------------------------------------------------------------------------


def test_message_text_is_never_logged(caplog_info: pytest.LogCaptureFixture) -> None:
    rig = Rig(
        personality=Personality.CUSTOM,
        custom=CUSTOM,
        voice=True,
        system_notifications=True,
        cooldown_seconds=0,
        escalation=True,
    )
    rig.distraction(1)
    rig.speaker.speaking = False
    rig.app_active = False
    rig.distraction(2, kind=DistractionKind.FOCUS_LOSS)
    rig.notifier.result = False
    rig.distraction(3)
    rig.app_active = True
    rig.dispatcher.on_app_activated(1)
    assert rig.shown[0][0] == SECRET
    assert any(text.startswith(DEFERRED_PREFIX + SECRET) for text, _ in rig.shown)
    assert rig.notifier.sent[0][1].startswith(SECRET)
    assert "custom message" in caplog_info.text
    assert "chemistry" not in caplog_info.text
    for record in caplog_info.records:
        assert "chemistry" not in record.getMessage()


# -- Phase 3.1: recovery, reminders, carry-over --------------------------------------------------


def test_waiting_intervention_is_delivered_when_the_cooldown_ends(
    caplog_info: pytest.LogCaptureFixture,
) -> None:
    rig = Rig()
    rig.distraction(1)
    rig.calm()
    rig.distraction(2, kind=DistractionKind.FOCUS_LOSS, advance=15)
    assert len(rig.shown) == 1
    rig.tick(13, 2, DistractionKind.FOCUS_LOSS)
    assert len(rig.shown) == 1
    rig.tick(1, 2, DistractionKind.FOCUS_LOSS)
    assert len(rig.shown) == 2
    assert "(focus_loss, friendly, escalation level 1, after cooldown; 2 this session)" in (
        caplog_info.text
    )
    assert caplog_info.text.count("waits for the cooldown") == 1, "logged once, not per tick"


def test_resolved_waiting_incident_is_logged_and_never_shown(
    caplog_info: pytest.LogCaptureFixture,
) -> None:
    rig = Rig()
    rig.distraction(1)
    rig.calm()
    rig.distraction(2, advance=5)
    rig.calm()
    for _ in range(60):
        rig.calm()
    assert len(rig.shown) == 1
    assert "Distraction incident 2 ended before the cooldown did; no intervention needed." in (
        caplog_info.text
    )


def test_reminders_are_delivered_and_labelled(caplog_info: pytest.LogCaptureFixture) -> None:
    rig = Rig(persistent_reminders=True)
    rig.distraction(1, kind=DistractionKind.FOCUS_LOSS)
    rig.tick(61, 1, DistractionKind.FOCUS_LOSS)
    assert len(rig.shown) == 3
    assert ", reminder 1; 2 this session)" in caplog_info.text
    assert ", reminder 2; 3 this session)" in caplog_info.text


def test_reminders_in_the_background_replace_the_held_message() -> None:
    rig = Rig(persistent_reminders=True)
    rig.app_active = False
    rig.distraction(1, kind=DistractionKind.FOCUS_LOSS)
    first = rig.dispatcher._deferred
    rig.tick(30, 1, DistractionKind.FOCUS_LOSS)
    assert rig.dispatcher._deferred is not first, "one slot: replaced, never stacked"
    rig.app_active = True
    rig.dispatcher.on_app_activated(1)
    assert len(rig.shown) == 1


def test_reminder_speech_is_skipped_while_still_speaking(
    caplog_info: pytest.LogCaptureFixture,
) -> None:
    rig = Rig(voice=True, persistent_reminders=True)
    rig.distraction(1)
    rig.tick(30, 1, DistractionKind.INACTIVITY)  # first message still "playing"
    assert len(rig.speaker.spoken) == 1
    assert len(rig.shown) == 2
    assert "voice skipped (already speaking)" in caplog_info.text


def test_carry_over_keeps_escalation_across_a_config_save() -> None:
    rig = Rig(escalation=True, cooldown_seconds=0)
    rig.distraction(1)
    rig.calm()
    rig.distraction(2)
    rig.dispatcher.on_session_ended(carry_over=True)
    assert rig.engine.session_incidents == 2
    rig.distraction(1, session=2)
    assert rig.engine.session_incidents == 3


def test_profile_close_forgets_cooldown_and_counts() -> None:
    rig = Rig(escalation=True)
    rig.distraction(1)
    rig.dispatcher.on_session_ended()
    rig.dispatcher.on_profile_closed()
    assert rig.engine.cooldown_remaining() == 0.0
    rig.distraction(1, session=2, advance=0)
    assert len(rig.shown) == 2


# -- OS notification text (v0.3.0 audit) ---------------------------------------------------------


def test_linux_notification_bodies_are_escaped_and_others_untouched() -> None:
    from anki_bully.integration.delivery import notification_body

    text = 'Focus! <a href="http://example.com"><img src="x"></a> & go'
    linux = notification_body(text, "linux")
    assert "<" not in linux
    assert ">" not in linux
    assert "&amp; go" in linux
    for platform in ("darwin", "win32"):
        assert notification_body(text, platform) == text
