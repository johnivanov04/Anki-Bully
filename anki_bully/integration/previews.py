"""Voice and notification previews for the settings dialog.

Previews go straight to the delivery channels. They never pass through the
intervention engine or the session tracker, so they create no incidents and
don't touch the cooldown, escalation counts, adaptive history or review
counts. The speech engine and tray icon are the same instances live
interventions use, which is what keeps a preview from talking over a live
message (and vice versa). Like the dispatcher, this module imports nothing
from Qt, and it never logs message text.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from ..core.messages import ComposedMessage, SpokenPart
from ..core.voice import NaturalVoiceStatus, VoiceType
from .interventions import NOTIFICATION_TITLE

PREVIEW_TAG = "preview"


class PreviewSpeaker(Protocol):
    @property
    def unavailable_reason(self) -> str | None: ...

    def is_speaking(self) -> bool: ...

    def speak(
        self,
        text: str,
        *,
        parts: Sequence[SpokenPart] = ...,
        volume: float | None = None,
        tag: str = ...,
        voice_type: VoiceType | None = None,
    ) -> bool: ...

    def stop(self, tag: str | None = None) -> None: ...

    def natural_status(self) -> NaturalVoiceStatus: ...

    def has_recording(self, parts: Sequence[SpokenPart]) -> bool: ...


class PreviewNotifier(Protocol):
    def available(self) -> bool: ...

    def notify(self, title: str, text: str) -> bool: ...


@dataclass(frozen=True)
class PreviewResult:
    ok: bool
    message: str
    """Shown to the user (never logged)."""


class PreviewService:
    def __init__(
        self,
        *,
        speaker: PreviewSpeaker | None,
        notifier: PreviewNotifier | None,
        show_notice: Callable[[str], None],
        audio_playing: Callable[[], bool],
        logger: logging.Logger,
    ) -> None:
        self._speaker = speaker
        self._notifier = notifier
        self._show_notice = show_notice
        self._audio_playing = audio_playing
        self._logger = logger

    def natural_voice_status(self) -> NaturalVoiceStatus:
        """For Settings: is the natural voice installed and usable?"""
        speaker = self._speaker
        if speaker is None:
            return NaturalVoiceStatus(False, reason="voice isn't available in this Anki")
        try:
            return speaker.natural_status()
        except Exception as exc:
            self._logger.warning("Natural voice check failed (%s).", type(exc).__name__)
            return NaturalVoiceStatus(False, reason="checking it failed (see the add-on log)")

    def test_voice(
        self,
        text: str,
        volume: float,
        *,
        voice_type: VoiceType = VoiceType.SYSTEM,
        samples: Sequence[ComposedMessage] = (),
    ) -> PreviewResult:
        """Speak ``text`` with the system voice, or for the natural voice the first of
        ``samples`` that has a recording (``text`` with the system voice if none has)."""
        speaker = self._speaker
        if speaker is None:
            return PreviewResult(False, "Voice isn't available in this Anki.")
        try:
            if self._audio_playing():
                return PreviewResult(False, "Card audio is playing. Try again when it ends.")
            if speaker.is_speaking():
                return PreviewResult(False, "Already speaking. Try again when it finishes.")
            parts: Sequence[SpokenPart] = ()
            note = ""
            natural = False
            if voice_type is VoiceType.NATURAL:
                status = speaker.natural_status()
                recorded = next((s for s in samples if speaker.has_recording(s.parts)), None)
                if not status.available:
                    note = (
                        f" The natural voice is unavailable ({status.reason}), "
                        "so this is the system voice."
                    )
                elif recorded is None:
                    note = " These messages have no recording yet, so this is the system voice."
                else:
                    text, parts, natural = recorded.text, recorded.parts, True
            if speaker.speak(
                text, parts=parts, volume=volume, tag=PREVIEW_TAG, voice_type=voice_type
            ):
                self._logger.info(
                    "Voice preview played (%s, volume %.0f%%).",
                    "natural voice" if natural else "system voice",
                    volume * 100,
                )
                if natural:
                    return PreviewResult(True, f"Playing the natural voice at {volume:.0%} volume.")
                return PreviewResult(True, f"Speaking a sample at {volume:.0%} volume.{note}")
            reason = speaker.unavailable_reason or "the speech engine didn't accept it"
            return PreviewResult(False, f"Voice is unavailable: {reason}.")
        except Exception as exc:
            self._logger.warning("Voice preview failed (%s).", type(exc).__name__)
            return PreviewResult(False, "Voice preview failed. See the add-on log.")

    def test_notification(self, text: str) -> PreviewResult:
        """Show the in-app notice and, where available, send an OS notification."""
        parts: list[str] = []
        ok = True
        try:
            self._show_notice(text)
            parts.append("In-app notice shown.")
        except Exception as exc:
            ok = False
            self._logger.warning("In-app notice preview failed (%s).", type(exc).__name__)
            parts.append("The in-app notice failed (see the add-on log).")
        notifier = self._notifier
        try:
            if notifier is None or not notifier.available():
                parts.append("OS notifications aren't available on this system.")
            elif notifier.notify(NOTIFICATION_TITLE, text):
                parts.append("OS notification sent. If none appears, check your system's settings.")
            else:
                ok = False
                parts.append("The OS notification couldn't be shown.")
        except Exception as exc:
            ok = False
            self._logger.warning("OS notification preview failed (%s).", type(exc).__name__)
            parts.append("The OS notification failed (see the add-on log).")
        self._logger.info("Notification preview shown.")
        return PreviewResult(ok, " ".join(parts))

    def stop(self) -> None:
        """Stop a preview still speaking (live interventions are left alone)."""
        if self._speaker is None:
            return
        try:
            self._speaker.stop(PREVIEW_TAG)
        except Exception as exc:
            self._logger.warning("Stopping the voice preview failed (%s).", type(exc).__name__)
