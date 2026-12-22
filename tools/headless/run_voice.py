"""Headless end-to-end check of the natural voice (Phase 5.2B) in a real, isolated Anki.

Usage (macOS, installed Anki's bundled packages, Python 3.13):

    QT_QPA_PLATFORM=offscreen uv run -p 3.13 --no-project python \\
        tools/headless/run_voice.py /Applications/Anki.app/Contents/Resources/app_packages \\
        /tmp/anki-bully-voice

Refuses to start Anki unless tools/headless/isolation.py can guarantee the
test instance can't talk to any other Anki (including yours) and uses a
throwaway base folder.

Uses **synthetic tones only** (tests/voice_fixtures.py), never the private
voice recordings: the add-on is copied with the packaging allowlist, which
leaves any installed voice out, and a test voice of generated tones is
written into the copy. Volume is 0. This checks real Qt Multimedia
decoding, completion, fallback, card-audio handling and release, not how it
sounds.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(REPO))

import aqt  # noqa: E402

from tools.headless.isolation import anki_argv, isolate_or_exit  # noqa: E402
from tools.package_addon import copy_addon  # noqa: E402

KEY, BASE = isolate_or_exit(aqt, Path(sys.argv[2]))

from aqt import gui_hooks  # noqa: E402
from aqt.profiles import ProfileManager  # noqa: E402
from aqt.qt import QMessageBox, QTimer  # noqa: E402

from anki_bully.core.distraction import DistractionKind  # noqa: E402
from anki_bully.core.messages import MESSAGES, Personality  # noqa: E402
from anki_bully.core.voice import build_index, clip_key  # noqa: E402
from tests.voice_fixtures import tone_wav, unsupported_wav  # noqa: E402

ProfileManager.setDefaultLang = lambda self, idx: self.setLang("en_US")  # type: ignore[method-assign]

F = Personality.FRIENDLY
F_VALUE = F.value
LINES = MESSAGES[F][DistractionKind.INACTIVITY][:3]
GOOD, DAMAGED, UNSUPPORTED = LINES

addon_dir = BASE / "addons21" / "anki_bully"
shutil.rmtree(addon_dir, ignore_errors=True)
copied = copy_addon(addon_dir)  # never your meta.json, user_files or private recordings
voice_dir = addon_dir / "voices" / "natural"
voice_dir.mkdir(parents=True)
entries = []
for text, audio in (
    (GOOD, tone_wav(0.4)),
    (DAMAGED, tone_wav(0.4)),
    (UNSUPPORTED, unsupported_wav()),
):
    name = f"{clip_key(F, text)}.wav"
    (voice_dir / name).write_bytes(audio)
    entries.append((F, text, name, hashlib.sha256(audio).hexdigest(), 1.0))
(voice_dir / "index.json").write_text(build_index("Synthetic tones", "test", entries))
# The repository's package was only needed to build the test voice: forget it, so Anki
# imports the isolated copy under the same name.
for name in [m for m in sys.modules if m == "anki_bully" or m.startswith(("anki_bully.", "tests"))]:
    del sys.modules[name]
(addon_dir / "meta.json").write_text(
    json.dumps(
        {"config": {"voice_volume": 0.0, "voice_interventions": True, "voice_type": "natural"}}
    )
)

STEPS: list[tuple[Callable[[], None], int]] = []
RESULTS: list[tuple[str, bool]] = []


def step(delay_ms: int = 400) -> Callable[[Callable[[], None]], Callable[[], None]]:
    def register(fn: Callable[[], None]) -> Callable[[], None]:
        STEPS.append((fn, delay_ms))
        return fn

    return register


def check(name: str, ok: bool) -> None:
    RESULTS.append((name, ok))
    print(f"[driver] {'PASS' if ok else 'FAIL'} {name}", flush=True)


def addon() -> Any:
    return sys.modules["anki_bully.integration.addon"]


def voice() -> Any:
    return addon()._voice


def message(text: str) -> Any:
    """A built-in Friendly message, from the add-on copy Anki loaded."""
    from anki_bully.core.messages import ComposedMessage, Personality, SpokenPart

    return ComposedMessage(text, False, (SpokenPart(text, Personality(F_VALUE)),))


def key(text: str) -> str:
    return hashlib.sha256(f"{F_VALUE}\0{text}".encode()).hexdigest()[:20]


def anki_audio_untouched() -> bool:
    from aqt.sound import av_player

    return av_player.current_player is None and av_player._enqueued == []


@step(1500)
def loaded() -> None:
    for w in aqt.mw.app.topLevelWidgets():
        if isinstance(w, QMessageBox) and w.isVisible():
            w.close()
    check("private recordings are not copied", not any("voices" in p.parts for p in copied))
    check("voice channel exists", voice() is not None)
    status = voice().natural_status()
    check("natural voice available", status.available)
    check("3 of 228 lines recorded", (status.recorded, status.total) == (3, 228))
    check(
        "card-audio hook registered",
        addon()._on_card_audio_started in gui_hooks.av_player_did_begin_playing._hooks,
    )


@step()
def preview_plays() -> None:
    previews = addon()._make_previews(aqt.mw)
    from anki_bully.core.voice import VoiceType

    check("driver keys match the add-on's", all(key(t) == clip_key(F, t) for t in LINES))
    result = previews.test_voice(GOOD, 0.0, voice_type=VoiceType.NATURAL, samples=[message(GOOD)])
    check("natural preview starts", result.message == "Playing the natural voice at 0% volume.")
    check("busy while playing", voice().is_speaking())
    check("Qt Multimedia player created", voice()._player is not None)


@step(2500)
def preview_finished() -> None:
    channel = voice()
    check("clip finished (end reported or deadline)", not channel.is_speaking())
    check("no playback failure", channel._failures == 0)
    check("Anki's audio untouched", anki_audio_untouched())


@step()
def card_audio_stops_it() -> None:
    channel = voice()
    started = channel.speak(GOOD, parts=message(GOOD).parts, volume=0.0)
    check("clip starts again", started and channel.is_speaking())
    gui_hooks.av_player_did_begin_playing(object(), object())  # card audio began
    check("card audio stops our clip", not channel.is_speaking())
    check("Anki's audio still untouched", anki_audio_untouched())


@step()
def damaged_file_falls_back() -> None:
    channel = voice()
    path = voice_dir / f"{key(DAMAGED)}.wav"
    path.write_bytes(path.read_bytes()[:-50] + b"\x00" * 50)
    channel.speak(DAMAGED, parts=message(DAMAGED).parts, volume=0.0)
    check("damaged clip not played", channel._playing is None)
    check("damaged clip excluded afterwards", key(DAMAGED) in channel._bad_keys)
    channel.stop()


@step()
def unsupported_codec_starts() -> None:
    channel = voice()
    started = channel.speak(UNSUPPORTED, parts=message(UNSUPPORTED).parts, volume=0.0)
    check("unsupported clip handed to Qt", started)


@step(2500)
def unsupported_codec_falls_back() -> None:
    channel = voice()
    check("unsupported codec reported as a failure", channel._failures == 1)
    check("not stuck playing it", channel._playing is None)
    channel.stop()
    check("one failure doesn't turn recordings off", channel.natural_status().available)


@step()
def settings_window() -> None:
    addon().open_settings()
    window = addon().settings_window()
    combo = window._voice_type
    check("voice choice shown", combo.currentData() == "natural")
    note = window._voice_note.text()
    check("note discloses AI and coverage", note.startswith("AI-generated voice; 1 of 228"))
    print(f"[driver] voice note: {note!r}", flush=True)
    combo.setCurrentIndex(combo.findData("system"))
    check("save succeeds", window.save())
    check("saved voice type", aqt.mw.addonManager.getConfig("anki_bully")["voice_type"] == "system")
    check("channel follows the saved choice", voice().voice_type.value == "system")


@step()
def update_releases_files() -> None:
    channel = voice()
    channel.voice_type = type(channel.voice_type)("natural")
    channel.speak(GOOD, parts=message(GOOD).parts, volume=0.0)
    addon()._on_addon_will_install(aqt.mw.addonManager, "anki_bully")
    check("update releases the player", channel._player is None and not channel.is_speaking())
    addon()._on_addon_did_install(aqt.mw.addonManager, "anki_bully")


@step()
def removal_tears_down() -> None:
    addon()._on_addons_will_delete(None, ["anki_bully"])
    check("removal releases the voice", voice() is None)
    check(
        "card-audio hook removed",
        addon()._on_card_audio_started not in gui_hooks.av_player_did_begin_playing._hooks,
    )


@step()
def quit_anki() -> None:
    failed = [name for name, ok in RESULTS if not ok]
    print(f"[driver] {len(RESULTS) - len(failed)} passed, {len(failed)} failed", flush=True)
    aqt.mw.unloadProfileAndExit()


def run_steps() -> None:
    def chain(i: int) -> None:
        if i >= len(STEPS):
            return
        fn, delay = STEPS[i]

        def go() -> None:
            try:
                fn()
            except Exception as exc:
                check(f"step {fn.__name__} raised {exc!r}", False)
            chain(i + 1)

        QTimer.singleShot(delay, go)

    chain(0)


gui_hooks.profile_did_open.append(run_steps)
sys.argv = anki_argv(BASE)
aqt.run()
