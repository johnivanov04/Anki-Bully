"""The voice channel: natural-voice recordings and system speech, one at a time.

One :class:`VoiceChannel` is shared by live interventions and the settings
dialog's previews (owned by :mod:`.addon`, released only in ``teardown()``).
It wraps the system :class:`~.delivery.QtSpeaker` and, for the natural voice,
a recording player, and keeps a single busy state across both: a recording
and system speech never overlap, and a new message never starts while
either is busy.

**Recordings.** The natural voice is a folder of pre-recorded built-in lines
(``voices/natural`` in the add-on folder) described by ``index.json`` (see
:mod:`..core.voice`). Nothing is generated at runtime. A clip is played only
if its file exists, is a regular file inside that folder and matches the
checksum in the index; otherwise that message uses the system voice. With no
folder (every public build until redistribution is approved), the natural
voice is unavailable and the system voice is used.

**Playback** uses ``QMediaPlayer`` from ``PyQt6.QtMultimedia``, which
``aqt.qt`` doesn't re-export. It's imported lazily, the first time a
recording is needed, and treated as unavailable on ``ImportError``. Anki's
card audio (``aqt.sound.av_player``) is never used: playing through it would
clear Anki's queue and interrupt card audio.

**Busy until** the player reports the end of the clip, an error, or a
deadline (the clip's length plus a margin) passes, whichever comes first.
A clip whose end was never confirmed is stopped at its deadline, and a
system utterance whose end was never confirmed is stopped before a
recording starts, so nothing plays over anything else. Each deadline timer
carries its clip's number: Anki retries a single-shot timer that fires
while a progress window is open, and stopping the timer can't cancel that
retry, so a late deadline for an earlier clip is ignored.

Failures fall back to the system voice for the rest of the message;
after :data:`MAX_CONSECUTIVE_FAILURES` failed clips in a row, recordings
are switched off until the add-on reloads.

**Card audio first.** When Anki starts playing card audio
(``av_player_did_begin_playing``, observed in :mod:`.addon`), anything this
channel is saying stops, and the rest of the message is dropped (nothing
moves on to its next part). Anki's own audio is never touched.

Message text is never logged.
"""

from __future__ import annotations

import contextlib
import functools
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from ..core.messages import SpokenPart
from ..core.storage import StorageError, read_voice_index, voice_clip_path
from ..core.voice import (
    MAX_CLIP_BYTES,
    MAX_INDEX_BYTES,
    NaturalVoiceStatus,
    PlayClip,
    SaySystem,
    Segment,
    VoiceIndex,
    VoiceType,
    parse_index,
    plan_speech,
)

CLIP_END_MARGIN_SECONDS = 3.0
"""Added to a clip's length for the deadline after which its end is assumed."""
MAX_CONSECUTIVE_FAILURES = 2


class SystemSpeaker(Protocol):
    """:class:`~.delivery.QtSpeaker`."""

    volume: float

    @property
    def unavailable_reason(self) -> str | None: ...

    def prepare(self) -> None: ...

    def is_speaking(self) -> bool: ...

    def speak(self, text: str, *, volume: float | None = None, tag: str = ...) -> bool: ...

    def stop(self, tag: str | None = None) -> None: ...

    def stop_unconfirmed(self) -> None: ...

    def shutdown(self) -> None: ...


class ClipPlayer(Protocol):
    def play(self, path: Path, volume: float) -> None:
        """Start playing ``path`` without blocking (raises if it can't start)."""

    def stop(self) -> None:
        """Stop and let go of the file."""

    def shutdown(self) -> None: ...


class TimerHandle(Protocol):
    def stop(self) -> None: ...

    def deleteLater(self) -> None: ...  # noqa: N802 (Qt API name)


PlayerFactory = Callable[[Callable[[], None], Callable[[str], None]], ClipPlayer]
"""``(on_finished, on_error) -> player``. Raises ``ImportError`` without Qt Multimedia."""
StartTimer = Callable[[int, Callable[[], None]], TimerHandle]
"""Starts a single-shot timer (milliseconds)."""


@dataclass
class _Step:
    segment: Segment
    rest: str
    """This step's text and everything after it (for falling back to system speech)."""


class VoiceChannel:
    def __init__(
        self,
        *,
        system: SystemSpeaker,
        folder: Path | None,
        logger: logging.Logger,
        start_timer: StartTimer,
        player_factory: PlayerFactory,
        voice_type: VoiceType = VoiceType.SYSTEM,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._system = system
        self._folder = folder
        self._logger = logger
        self._start_timer = start_timer
        self._player_factory = player_factory
        self.voice_type = voice_type
        self._clock = clock
        self._index: VoiceIndex | None = None
        self._index_loaded = False
        self._index_problem: str | None = None
        self._player: ClipPlayer | None = None
        self._player_problem: str | None = None
        self._disabled_reason: str | None = None
        self._failures = 0
        self._bad_keys: set[str] = set()
        # The message being played from recordings, if any.
        self._steps: list[_Step] = []
        self._playing: _Step | None = None
        self._deadline: float | None = None
        self._clip_number = 0
        """Counts clips started; a deadline callback for an earlier clip is ignored."""
        self._timer: TimerHandle | None = None
        self._tag: str | None = None
        self._volume = 1.0

    # -- Settings ----------------------------------------------------------------------------

    @property
    def volume(self) -> float:
        return self._system.volume

    @volume.setter
    def volume(self, value: float) -> None:
        self._system.volume = value

    @property
    def unavailable_reason(self) -> str | None:
        """Why the system voice can't be used (``None`` if it's fine so far)."""
        return self._system.unavailable_reason

    def natural_status(self) -> NaturalVoiceStatus:
        index = self._load_index()
        if index is None:
            return NaturalVoiceStatus(False, reason=self._index_problem)
        reason = self._disabled_reason or self._player_problem
        if not index.clips:
            reason = reason or "no usable recordings are installed"
        return NaturalVoiceStatus(
            available=reason is None,
            voice=index.voice,
            status=index.status,
            recorded=len(index.clips) - len(self._bad_keys & set(index.clips)),
            total=index.total,
            reason=reason,
        )

    def has_recording(self, parts: Sequence[SpokenPart]) -> bool:
        """Would this message start with a natural-voice recording?"""
        if not parts:
            return False
        return isinstance(plan_speech("", parts, self._recorded_keys())[0], PlayClip)

    # -- The Speaker interface (dispatcher and previews) ---------------------------------------

    def prepare(self) -> None:
        """Load what the next message needs, ahead of time."""
        self._system.prepare()
        if self.voice_type is VoiceType.NATURAL and self._recorded_keys():
            self._ensure_player()

    def is_speaking(self) -> bool:
        return self._clip_busy() or self._system.is_speaking()

    def speak(
        self,
        text: str,
        *,
        parts: Sequence[SpokenPart] = (),
        volume: float | None = None,
        tag: str = "intervention",
        voice_type: VoiceType | None = None,
    ) -> bool:
        """Start speaking without blocking. ``False`` if busy or no voice is available.

        ``voice_type`` overrides the saved choice (previews of unsaved settings).
        """
        if self.is_speaking():
            return False
        chosen = voice_type or self.voice_type
        level = self._system.volume if volume is None else volume
        segments: tuple[Segment, ...] = (SaySystem(text),)
        if chosen is VoiceType.NATURAL:
            segments = plan_speech(text, parts, self._recorded_keys())
        if isinstance(segments[0], SaySystem):
            if chosen is VoiceType.NATURAL:
                self._logger.info("Voice: system voice (no recording for this message).")
            return self._system.speak(text, volume=level, tag=tag)
        self._steps = _steps(segments, parts)
        self._tag = tag
        self._volume = level
        return self._advance()

    def stop(self, tag: str | None = None) -> None:
        """Stop speaking. With ``tag``, only if the current message has that tag."""
        if tag is None or tag == self._tag:
            self._end_clip(stop=True)
        self._system.stop(tag)

    def on_card_audio_started(self) -> None:
        """Anki began playing card audio: stop talking (its audio is left alone).

        Doesn't ask :meth:`is_speaking`: a clip past its deadline would move on to
        the message's next part first, starting audio only to stop it.
        """
        if self._playing is not None or self._system.is_speaking():
            self.stop()
            self._logger.info("Card audio started; stopped Anki Bully's voice.")

    def release_files(self) -> None:
        """Stop and let go of every recording file (before the add-on is updated)."""
        self.stop()
        player, self._player = self._player, None
        if player is not None:
            player.shutdown()

    def shutdown(self) -> None:
        self.release_files()
        self._system.shutdown()
        self._index = None
        self._index_loaded = False
        self._index_problem = None
        self._player_problem = None
        self._disabled_reason = None
        self._failures = 0
        self._bad_keys.clear()

    # -- Recordings ------------------------------------------------------------------------------

    def _recorded_keys(self) -> set[str]:
        if self._disabled_reason is not None or self._player_problem is not None:
            return set()
        index = self._load_index()
        if index is None:
            return set()
        return set(index.clips) - self._bad_keys

    def _load_index(self) -> VoiceIndex | None:
        if self._index_loaded:
            return self._index
        self._index_loaded = True
        if self._folder is None:
            self._index_problem = "the natural voice isn't installed"
            return None
        try:
            data = read_voice_index(self._folder, limit=MAX_INDEX_BYTES)
        except StorageError as exc:
            self._index_problem = "its recordings couldn't be read"
            self._logger.warning("Natural voice unavailable: %s", exc)
            return None
        if data is None:
            self._index_problem = "the natural voice isn't installed"
            self._logger.info("Natural voice: not installed; the system voice is used.")
            return None
        try:
            index = parse_index(data)
        except ValueError:
            self._index_problem = "its recordings index is invalid"
            self._logger.warning("Natural voice unavailable: the recordings index is invalid.")
            return None
        self._index = index
        self._logger.info(
            "Natural voice: %d of %d lines recorded (%s)%s.",
            len(index.clips),
            index.total,
            index.status,
            f"; ignored {index.ignored} outdated or invalid entries" if index.ignored else "",
        )
        return index

    def _ensure_player(self) -> ClipPlayer | None:
        if self._player is not None or self._player_problem is not None:
            return self._player
        try:
            self._player = self._player_factory(self._on_clip_finished, self._on_clip_error)
        except ImportError:
            self._player_problem = "Qt Multimedia isn't available in this Anki"
        except Exception as exc:
            self._player_problem = f"the audio player failed to load ({type(exc).__name__})"
        if self._player_problem is not None:
            self._logger.warning(
                "Natural voice unavailable: %s; using the system voice.", self._player_problem
            )
        return self._player

    def _clip_busy(self) -> bool:
        if self._playing is None:
            return False
        if self._deadline is not None and self._clock() >= self._deadline:
            self._on_deadline()
        return self._playing is not None

    def _advance(self) -> bool:
        """Start the next step. ``True`` if something started."""
        tag = self._tag or "intervention"
        while self._steps:
            step = self._steps.pop(0)
            segment = step.segment
            if isinstance(segment, SaySystem):
                self._clear_sequence()
                return self._system.speak(segment.text, volume=self._volume, tag=tag)
            if self._start_clip(step, segment):
                return True
            # This clip can't play: the rest of the message uses the system voice.
            self._clear_sequence()
            self._logger.info("Voice: a recording couldn't play; using the system voice.")
            return self._system.speak(step.rest, volume=self._volume, tag=tag)
        self._clear_sequence()
        return False

    def _start_clip(self, step: _Step, segment: PlayClip) -> bool:
        index = self._index
        clip = index.clips.get(segment.key) if index is not None else None
        player = self._ensure_player()
        if clip is None or player is None or self._folder is None:
            return False
        path = voice_clip_path(self._folder, clip.file, clip.sha256, limit=MAX_CLIP_BYTES)
        if path is None:
            self._bad_keys.add(segment.key)
            self._logger.warning(
                "Natural voice: a recording is missing or failed its integrity check; "
                "that line uses the system voice."
            )
            return False
        # A system utterance whose end was never confirmed may still be audible.
        self._system.stop_unconfirmed()
        try:
            player.play(path, self._volume)
        except Exception as exc:
            self._logger.warning(
                "Natural voice: playback failed to start (%s).", type(exc).__name__
            )
            self._note_failure(segment.key)
            return False
        self._playing = step
        self._clip_number += 1
        self._deadline = self._clock() + clip.seconds + CLIP_END_MARGIN_SECONDS
        self._start_deadline_timer(clip.seconds + CLIP_END_MARGIN_SECONDS)
        return True

    def _start_deadline_timer(self, seconds: float) -> None:
        self._cancel_timer()
        callback = functools.partial(self._on_deadline_timer, self._clip_number)
        try:
            self._timer = self._start_timer(round(seconds * 1000), callback)
        except Exception as exc:
            # The deadline is still checked whenever the channel is asked if it's busy.
            self._logger.debug("Voice deadline timer failed (%s).", type(exc).__name__)

    def _cancel_timer(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    def _on_clip_finished(self) -> None:
        if self._playing is None:
            return
        self._failures = 0
        self._finish_clip()
        self._advance()

    def _on_clip_error(self, kind: str) -> None:
        step = self._playing
        if step is None:
            return
        tag = self._tag or "intervention"
        assert isinstance(step.segment, PlayClip)
        self._logger.warning("Natural voice: a recording couldn't be played (%s).", kind)
        self._note_failure(step.segment.key)
        self._finish_clip(stop=True)
        self._clear_sequence()
        self._system.speak(step.rest, volume=self._volume, tag=tag)

    def _on_deadline_timer(self, clip_number: int) -> None:
        if clip_number != self._clip_number:
            return  # a late retry for an earlier clip (see the module docstring)
        self._on_deadline()

    def _on_deadline(self) -> None:
        if self._playing is None:
            self._cancel_timer()
            return
        self._logger.debug("Recording end not reported; stopped it and treated it as finished.")
        self._finish_clip(stop=True)  # it may still be audible: never play over it
        self._advance()

    def _note_failure(self, key: str) -> None:
        self._bad_keys.add(key)
        self._failures += 1
        if self._failures >= MAX_CONSECUTIVE_FAILURES and self._disabled_reason is None:
            self._disabled_reason = "recordings couldn't be played on this system"
            self._logger.warning(
                "Natural voice turned off until Anki Bully reloads: %d recordings in a row "
                "failed to play. Using the system voice.",
                self._failures,
            )

    def _finish_clip(self, *, stop: bool = False) -> None:
        was_playing = self._playing is not None
        self._playing = None
        self._deadline = None
        self._cancel_timer()
        if stop and was_playing and self._player is not None:
            self._player.stop()

    def _end_clip(self, *, stop: bool) -> None:
        self._finish_clip(stop=stop)
        self._clear_sequence()

    def _clear_sequence(self) -> None:
        self._steps = []
        if self._playing is None:
            self._tag = None


def _steps(segments: Sequence[Segment], parts: Sequence[SpokenPart]) -> list[_Step]:
    steps: list[_Step] = []
    for i, segment in enumerate(segments):
        if isinstance(segment, SaySystem):
            rest = segment.text
        else:
            rest = " ".join(p.text for p in parts[i:])
        steps.append(_Step(segment, rest))
    return steps


# -- Qt Multimedia ---------------------------------------------------------------------------


class QtClipPlayer:
    """``QMediaPlayer`` + ``QAudioOutput``, created on first use.

    Both are created by this class (parented to Anki's main window) and
    released with ``deleteLater()`` in :meth:`shutdown`. Signal handlers are
    bound methods and are disconnected first, so a late signal can't reach a
    released player.

    ``QAudioOutput`` stays on the device that was the default when it was
    created (Qt 6.9-6.11 don't follow changes), so each clip first selects the
    *current* default output (a default-constructed ``QAudioDevice``; Qt
    resolves it at that moment, and does nothing if it hasn't changed). Plugged-in
    headphones are used, like Anki's own card audio. No devices are listed.

    Qt's signals are passed on to the channel on the *next* event-loop turn,
    never from inside the signal: the channel reacts by stopping the player or
    starting the next clip, and changing a ``QMediaPlayer``'s source while it
    is still emitting ``errorOccurred`` crashed (seen with Qt 6.11's FFmpeg
    backend). Each event carries the clip's generation, so a late event for
    an earlier clip is dropped.
    """

    def __init__(
        self, parent: Any, on_finished: Callable[[], None], on_error: Callable[[str], None]
    ) -> None:
        # Not re-exported by aqt.qt. Anki 25.07+ is PyQt6-only.
        from PyQt6.QtMultimedia import QAudioDevice, QAudioOutput, QMediaPlayer

        self._default_device: Any = QAudioDevice
        self._on_finished = on_finished
        self._on_error = on_error
        self._generation = 0
        self._closed = False
        self._output: Any = QAudioOutput(parent)
        self._player: Any = QMediaPlayer(parent)
        self._player.setAudioOutput(self._output)
        self._player.mediaStatusChanged.connect(self._status_changed)
        self._player.errorOccurred.connect(self._error_occurred)

    def play(self, path: Path, volume: float) -> None:
        from aqt.qt import QUrl

        self._generation += 1
        self._output.setDevice(self._default_device())  # the default output right now
        self._output.setVolume(volume)
        self._player.setSource(QUrl.fromLocalFile(str(path)))
        self._player.play()

    def stop(self) -> None:
        from aqt.qt import QUrl

        self._generation += 1
        self._player.stop()
        self._player.setSource(QUrl())  # closes the file (Windows can't replace open files)

    def shutdown(self) -> None:
        self._closed = True
        player, output = self._player, self._output
        for signal, slot in (
            (player.mediaStatusChanged, self._status_changed),
            (player.errorOccurred, self._error_occurred),
        ):
            with contextlib.suppress(TypeError, RuntimeError):
                signal.disconnect(slot)
        with contextlib.suppress(RuntimeError):  # Qt already deleted it (Anki is closing)
            self.stop()
        for obj in (player, output):
            with contextlib.suppress(RuntimeError):
                obj.deleteLater()

    def _status_changed(self, status: object) -> None:
        name = str(getattr(status, "name", ""))
        if name == "EndOfMedia":
            self._post(None)
        elif name == "InvalidMedia":
            self._post("InvalidMedia")

    def _error_occurred(self, error: object, _description: str = "") -> None:
        # The description may contain the file path; only the error kind is passed on.
        name = str(getattr(error, "name", "unknown"))
        if name != "NoError":
            self._post(name)

    def _post(self, error: str | None) -> None:
        from aqt.qt import QTimer

        QTimer.singleShot(0, functools.partial(self._deliver, self._generation, error))

    def _deliver(self, generation: int, error: str | None) -> None:
        if self._closed or generation != self._generation:
            return  # released, or about an earlier clip
        if error is None:
            self._on_finished()
        else:
            self._on_error(error)
