"""Real Qt Multimedia playback (Phase 5.2B), with synthetic tones only.

Skipped without Anki's ``aqt``/PyQt6. Runs offscreen in CI on macOS, Windows and
Linux; whether a sound is *heard* can't be checked here, only that decoding,
completion, errors and release behave (see docs/DEVELOPMENT.md for manual checks).
"""

from __future__ import annotations

import gc
import logging
import os
import time
import warnings
from pathlib import Path
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
qt = pytest.importorskip("aqt.qt", reason="needs Anki's aqt and PyQt6")
# exc_type: on Linux without libpulse the module exists but can't load (ImportError).
multimedia = pytest.importorskip(
    "PyQt6.QtMultimedia", reason="needs Qt Multimedia", exc_type=ImportError
)

from anki_bully.core.distraction import DistractionKind  # noqa: E402
from anki_bully.core.messages import MESSAGES, Personality, SpokenPart  # noqa: E402
from anki_bully.core.voice import VoiceType  # noqa: E402
from anki_bully.integration.voice import QtClipPlayer, VoiceChannel  # noqa: E402
from tests.voice_fixtures import (  # noqa: E402
    TONE_OPUS_SECONDS,
    AudioOutputDidNotStart,
    install_voice,
    tone_opus,
    tone_wav,
    unsupported_wav,
)

TIMEOUT = 8.0

# Synthetic tones: (file name, bytes, length in seconds). Ogg Opus is the shipping
# format; WAV is what the other tests generate.
TONES = {
    "opus": ("tone.ogg", tone_opus(), TONE_OPUS_SECONDS),
    "wav": ("tone.wav", tone_wav(0.3), 0.3),
}


@pytest.fixture(scope="module")
def app() -> Any:
    return qt.QApplication.instance() or qt.QApplication([])


class Events:
    def __init__(self) -> None:
        self.finished = 0
        self.errors: list[str] = []

    def on_finished(self) -> None:
        self.finished += 1

    def on_error(self, kind: str) -> None:
        self.errors.append(kind)


def wait_until(app: Any, done: Any, timeout: float = TIMEOUT) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end and not done():
        app.processEvents(qt.QEventLoop.ProcessEventsFlag.AllEvents, 20)


@pytest.mark.parametrize("fmt", TONES)
def test_a_valid_clip_plays_to_its_end_or_reports_why_not(
    app: Any, tmp_path: Path, fmt: str
) -> None:
    """Qt reports an outcome for a valid clip, or the operating system never started
    audio output, and then stopping is still immediate.

    - With an output device that works, the clip plays to its end.
    - Without one (the Windows and Linux CI runners), Qt either plays it silently to its
      end (seen on Linux) or reports an error.
    - Neither: macOS's audio server sometimes can't start output at all (seen on a
      developer Mac, where macOS's own ``afplay`` failed with "AudioQueueStart failed
      (-66681)" at the same time). The clip loads (``BufferedMedia``) but its position
      stops short of the end (0 for WAV, the decoder's first frames for Opus), and Qt
      reports nothing. That is what the channel's deadline is for, so
      here the test checks what the add-on relies on: nothing blocks Anki's UI thread
      (stopping and releasing return at once) and no late event arrives afterwards.
      A warning names the condition in the test summary.

    Decoding itself is checked without a device below."""
    name, data, _seconds = TONES[fmt]
    clip = tmp_path / name
    clip.write_bytes(data)
    events = Events()
    player = QtClipPlayer(None, events.on_finished, events.on_error)
    try:
        player.play(clip, 0.0)
        wait_until(app, lambda: events.finished or events.errors)
        reported = events.finished == 1 or bool(events.errors)
        if not reported:
            qt_player = player._player
            assert qt_player.mediaStatus().name == "BufferedMedia", "it didn't even load"
            stalled_at = qt_player.position()
            wait_until(app, lambda: False, timeout=0.5)
            assert qt_player.position() == stalled_at, "it plays, but its end wasn't reported"
            assert stalled_at < qt_player.duration(), "it reached the end unreported"
            started = time.monotonic()
            player.stop()
            player.shutdown()
            assert time.monotonic() - started < 1.0, "stopping a stalled clip blocked"
            wait_until(app, lambda: bool(events.finished or events.errors), timeout=0.5)
            assert (events.finished, events.errors) == (0, []), "an event after release"
            warnings.warn(
                "The operating system didn't start audio output for a valid clip "
                "(nothing played, nothing reported); checked that stopping stays "
                "immediate. Playback to the end wasn't verified on this run.",
                AudioOutputDidNotStart,
                stacklevel=1,
            )
            return
        if multimedia.QMediaDevices.audioOutputs():
            # With a working output device, a valid clip plays to its end.
            assert events.finished == 1
            assert events.errors == []
    finally:
        player.shutdown()
        app.processEvents()


@pytest.mark.parametrize("fmt", TONES)
def test_recordings_decode_without_an_audio_device(app: Any, tmp_path: Path, fmt: str) -> None:
    """Decoding needs no output device, so this runs for real on every CI runner
    (Windows and Linux have none): Anki's bundled FFmpeg decodes the whole tone. It
    proves decoding only, not that anything is heard."""
    name, data, seconds = TONES[fmt]
    clip = tmp_path / name
    clip.write_bytes(data)
    decoder = multimedia.QAudioDecoder()
    decoded: list[int] = []
    errors: list[str] = []
    done: list[bool] = []
    decoder.bufferReady.connect(lambda: decoded.append(decoder.read().duration()))
    decoder.error.connect(lambda error: errors.append(error.name))
    decoder.finished.connect(lambda: done.append(True))
    try:
        decoder.setSource(qt.QUrl.fromLocalFile(str(clip)))
        decoder.start()
        wait_until(app, lambda: done or errors)
        assert errors == []
        assert done, "decoding never finished"
        assert sum(decoded) / 1e6 == pytest.approx(seconds, abs=0.05)
    finally:
        decoder.stop()
        # The callbacks capture the decoder: disconnect them so no cycle keeps a
        # wrapper for an object Qt is about to delete.
        for signal in (decoder.bufferReady, decoder.error, decoder.finished):
            signal.disconnect()
        decoder.deleteLater()
        app.processEvents()


@pytest.mark.parametrize("fmt", [*TONES, "garbage"])
def test_the_player_loads_recordings_without_an_audio_device(
    app: Any, tmp_path: Path, fmt: str
) -> None:
    """The same QMediaPlayer the add-on uses opens a valid recording (length and audio
    stream known) and rejects a damaged one, with or without an output device."""
    name, data, seconds = TONES.get(fmt, ("bad.ogg", b"OggS" + b"\x00" * 4000, 0.0))
    clip = tmp_path / name
    clip.write_bytes(data)
    player = multimedia.QMediaPlayer()
    status = multimedia.QMediaPlayer.MediaStatus
    try:
        player.setSource(qt.QUrl.fromLocalFile(str(clip)))
        wait_until(app, lambda: player.mediaStatus() in (status.LoadedMedia, status.InvalidMedia))
        if fmt == "garbage":
            assert player.mediaStatus() == status.InvalidMedia
        else:
            assert player.mediaStatus() == status.LoadedMedia
            assert player.hasAudio()
            assert player.duration() / 1000 == pytest.approx(seconds, abs=0.05)
    finally:
        player.setSource(qt.QUrl())
        player.deleteLater()
        app.processEvents()


@pytest.mark.parametrize("damage", ["unsupported", "garbage", "truncated"])
def test_undecodable_audio_reports_an_error(app: Any, tmp_path: Path, damage: str) -> None:
    clip = tmp_path / "bad.wav"
    data = {
        "unsupported": unsupported_wav(),
        "garbage": b"OggS" + b"\x00" * 4000,
        "truncated": tone_wav(0.3)[:30],
    }[damage]
    clip.write_bytes(data)
    events = Events()
    player = QtClipPlayer(None, events.on_finished, events.on_error)
    try:
        player.play(clip, 0.0)
        wait_until(app, lambda: events.finished or events.errors)
        assert events.errors, f"{damage}: no error reported"
    finally:
        player.shutdown()
        app.processEvents()


def test_stop_releases_the_file(app: Any, tmp_path: Path) -> None:
    """Windows can't replace an open file during an add-on update."""
    clip = tmp_path / "tone.wav"
    clip.write_bytes(tone_wav(2.0))
    events = Events()
    player = QtClipPlayer(None, events.on_finished, events.on_error)
    try:
        player.play(clip, 0.0)
        app.processEvents()
        player.stop()
        app.processEvents()
        clip.unlink()  # fails on Windows if the file were still open
        assert not clip.exists()
    finally:
        player.shutdown()


def test_each_clip_uses_the_current_default_output(app: Any, tmp_path: Path) -> None:
    """QAudioOutput stays on the device that was the default when it was created, so
    headphones plugged in later would be ignored: every clip re-selects the default."""
    clip = tmp_path / "tone.wav"
    clip.write_bytes(tone_wav(0.2))
    events = Events()
    player = QtClipPlayer(None, events.on_finished, events.on_error)
    output = player._output
    default = multimedia.QMediaDevices.defaultAudioOutput()
    others = [d for d in multimedia.QMediaDevices.audioOutputs() if d != default]
    try:
        if others:  # a second output exists (a developer machine): switch away first
            output.setDevice(others[0])
            assert output.device() == others[0]
        player.play(clip, 0.0)
        app.processEvents()
        assert output.device() == default, "the current default output is used"
        player.stop()
        # The choice is made at each play: a deliberately set device doesn't stick.
        if others:
            output.setDevice(others[0])
            player.play(clip, 0.0)
            assert output.device() == default
    finally:
        player.shutdown()
        app.processEvents()


def test_repeated_creation_and_destruction(app: Any, tmp_path: Path) -> None:
    """The Linux CI crash class: no stale wrappers, no signals into released players."""
    clip = tmp_path / "tone.wav"
    clip.write_bytes(tone_wav(0.2))
    for _ in range(25):
        events = Events()
        player = QtClipPlayer(None, events.on_finished, events.on_error)
        player.play(clip, 0.0)
        app.processEvents()
        player.shutdown()
        app.processEvents()
        del player
        gc.collect()
    qt.QApplication.sendPostedEvents(None, qt.QEvent.Type.DeferredDelete.value)
    app.processEvents()


class System:
    """A system voice that only records what it was asked to say."""

    volume = 0.0
    unavailable_reason = None

    def __init__(self) -> None:
        self.spoken: list[str] = []

    def prepare(self) -> None: ...

    def is_speaking(self) -> bool:
        return False

    def speak(self, text: str, *, volume: float | None = None, tag: str = "") -> bool:
        self.spoken.append(text)
        return True

    def stop(self, tag: str | None = None) -> None: ...

    def stop_unconfirmed(self) -> None: ...

    def shutdown(self) -> None: ...


def _real_channel(folder: Path, system: System, timers: list[Any]) -> VoiceChannel:
    def start_timer(ms: int, callback: Any) -> Any:
        timer = qt.QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(callback)
        timer.start(ms)
        timers.append(timer)
        return timer

    return VoiceChannel(
        system=system,
        folder=folder,
        logger=logging.getLogger("test.voice.qt"),
        start_timer=start_timer,
        player_factory=lambda f, e: QtClipPlayer(None, f, e),
        voice_type=VoiceType.NATURAL,
    )


def test_the_channel_falls_back_when_real_playback_fails(app: Any, tmp_path: Path) -> None:
    """End to end with real Qt Multimedia: a clip Qt can't decode, then the system voice."""
    line = MESSAGES[Personality.FRIENDLY][DistractionKind.INACTIVITY][0]
    folder = tmp_path / "natural"
    install_voice(folder, [(Personality.FRIENDLY, line)], audio=unsupported_wav())
    system = System()
    timers: list[Any] = []
    channel = _real_channel(folder, system, timers)
    try:
        assert channel.speak(line, parts=(SpokenPart(line, Personality.FRIENDLY),), volume=0.0)
        wait_until(app, lambda: system.spoken)
        assert system.spoken == [line]
        assert not channel.is_speaking()
    finally:
        channel.shutdown()
        app.processEvents()


def test_the_channel_plays_an_opus_recording_or_falls_back(app: Any, tmp_path: Path) -> None:
    """End to end in the shipping format. With an output device the recording plays to
    its end and the system voice isn't used; without one (Windows and Linux CI) the
    message is still spoken, by the system voice. Never both, never neither."""
    line = MESSAGES[Personality.STRICT][DistractionKind.FOCUS_LOSS][0]
    folder = tmp_path / "natural"
    install_voice(
        folder,
        [(Personality.STRICT, line)],
        audio=tone_opus(),
        seconds=TONE_OPUS_SECONDS,
        suffix=".ogg",
    )
    system = System()
    timers: list[Any] = []
    channel = _real_channel(folder, system, timers)
    try:
        assert channel.natural_status().recorded == 1
        assert channel.speak(line, parts=(SpokenPart(line, Personality.STRICT),), volume=0.0)
        assert channel.is_speaking()
        wait_until(app, lambda: not channel.is_speaking())
        assert not channel.is_speaking(), "the recording never ended"
        if multimedia.QMediaDevices.audioOutputs():
            assert system.spoken == [], "played the recording, no fallback"
        else:
            assert system.spoken in ([], [line])
    finally:
        channel.shutdown()
        app.processEvents()


def test_events_never_arrive_inside_qts_signal_or_for_an_earlier_clip(
    app: Any, tmp_path: Path
) -> None:
    """Reacting inside ``errorOccurred`` (stopping, or starting the next clip) crashed
    Qt 6.11's FFmpeg backend: events are delivered on a later event-loop turn, and an
    event about a clip that has since been stopped is dropped."""
    bad = tmp_path / "bad.wav"
    bad.write_bytes(unsupported_wav())
    good = tmp_path / "tone.wav"
    good.write_bytes(tone_wav(0.3))
    events = Events()
    player = QtClipPlayer(None, events.on_finished, events.on_error)
    try:
        player.play(bad, 0.0)
        player.stop()  # before Qt reported anything about it
        wait_until(app, lambda: False, timeout=1.0)
        assert events.errors == []
        assert events.finished == 0
        # Reacting to an error by playing the next clip, as the channel does.
        player.play(bad, 0.0)
        wait_until(app, lambda: events.errors)
        assert events.errors
        player.play(good, 0.0)
        wait_until(app, lambda: events.finished or len(events.errors) > 1)
    finally:
        player.shutdown()
        app.processEvents()
