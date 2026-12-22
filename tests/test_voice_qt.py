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
from tests.voice_fixtures import install_voice, tone_wav, unsupported_wav  # noqa: E402

TIMEOUT = 8.0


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


def test_a_valid_clip_plays_to_its_end_or_reports_why_not(app: Any, tmp_path: Path) -> None:
    """With an audio device the end is reported; without one (some CI machines) Qt
    reports an error. Either way it's never silent and never crashes."""
    clip = tmp_path / "tone.wav"
    clip.write_bytes(tone_wav(0.3))
    events = Events()
    player = QtClipPlayer(None, events.on_finished, events.on_error)
    try:
        player.play(clip, 0.0)
        wait_until(app, lambda: events.finished or events.errors)
        assert events.finished == 1 or events.errors, "no end and no error reported"
        if multimedia.QMediaDevices.audioOutputs():
            # With a real output device, a valid clip must play to its end.
            assert events.finished == 1
            assert events.errors == []
    finally:
        player.shutdown()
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


def test_the_channel_falls_back_when_real_playback_fails(app: Any, tmp_path: Path) -> None:
    """End to end with real Qt Multimedia: a clip Qt can't decode, then the system voice."""
    line = MESSAGES[Personality.FRIENDLY][DistractionKind.INACTIVITY][0]
    folder = tmp_path / "natural"
    install_voice(folder, [(Personality.FRIENDLY, line)], audio=unsupported_wav())

    class System:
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

        def shutdown(self) -> None: ...

    system = System()
    timers: list[Any] = []

    def start_timer(ms: int, callback: Any) -> Any:
        timer = qt.QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(callback)
        timer.start(ms)
        timers.append(timer)
        return timer

    channel = VoiceChannel(
        system=system,
        folder=folder,
        logger=logging.getLogger("test.voice.qt"),
        start_timer=start_timer,
        player_factory=lambda f, e: QtClipPlayer(None, f, e),
        voice_type=VoiceType.NATURAL,
    )
    try:
        assert channel.speak(line, parts=(SpokenPart(line, Personality.FRIENDLY),), volume=0.0)
        wait_until(app, lambda: system.spoken)
        assert system.spoken == [line]
        assert not channel.is_speaking()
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
