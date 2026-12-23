"""Natural voice (Phase 5.2B): recording keys, the index, planning and the voice channel."""

from __future__ import annotations

import json
import logging
import random
from pathlib import Path

import pytest

from anki_bully.core.distraction import DistractionKind
from anki_bully.core.messages import (
    BUILT_IN_PERSONALITIES,
    ESCALATION_LINES,
    GENERIC_MESSAGES,
    GENERIC_REMINDERS,
    MESSAGES,
    REMINDER_MESSAGES,
    CustomMessages,
    MessagePicker,
    Personality,
    SpokenPart,
)
from anki_bully.core.voice import (
    KEY_LENGTH,
    MAX_RECORDED_COUNT,
    PlayClip,
    SaySystem,
    VoiceType,
    build_index,
    clip_key,
    library_keys,
    library_lines,
    parse_index,
    plan_speech,
)
from anki_bully.integration.delivery import QtSpeaker
from anki_bully.integration.voice import (
    CLIP_END_MARGIN_SECONDS,
    MAX_CONSECUTIVE_FAILURES,
    VoiceChannel,
)
from tests.fakes import (
    FakeAnki,
    FakeClipPlayer,
    FakeClock,
    FakeTextToSpeech,
    FakeTimerFactory,
    make_channel,
)
from tests.voice_fixtures import install_voice

F = Personality.FRIENDLY
S = Personality.STRICT
R = Personality.RUTHLESS
HELLO = MESSAGES[F][DistractionKind.INACTIVITY][0]
AWAY = MESSAGES[F][DistractionKind.FOCUS_LOSS][0]
ESCALATE_2 = ESCALATION_LINES[F][2][0].format(count=2)
ESCALATE_3 = ESCALATION_LINES[F][3][0].format(count=3)
SECRET = "My secret line about the Krebs cycle."


@pytest.fixture
def log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG)
    return caplog


# -- Keys and the library ------------------------------------------------------------------------


def test_keys_are_stable_short_hex_and_include_the_personality() -> None:
    key = clip_key(F, HELLO)
    assert key == clip_key(F, HELLO)
    assert len(key) == KEY_LENGTH
    assert int(key, 16) >= 0
    assert clip_key(S, HELLO) != key, "same words, another personality: another recording"


def test_an_edited_line_gets_a_new_key() -> None:
    """So an old recording can never play for changed text."""
    assert clip_key(F, HELLO) != clip_key(F, HELLO.replace("ready", "waiting"))
    assert clip_key(F, HELLO) != clip_key(F, HELLO + " ")


def test_the_library_is_every_built_in_line_plus_escalation_counts() -> None:
    lines = library_lines()
    assert len(lines) == len(set(lines))
    for tone in BUILT_IN_PERSONALITIES:
        pools = [*MESSAGES[tone].values(), GENERIC_MESSAGES[tone]]
        pools += [*REMINDER_MESSAGES[tone].values(), GENERIC_REMINDERS[tone]]
        for pool in pools:
            for text in pool:
                assert (tone, text) in lines
        for template in ESCALATION_LINES[tone][2]:
            assert (tone, template.format(count=2)) in lines
            assert (tone, template.format(count=3)) not in lines, "level 2 is only count 2"
        for template in ESCALATION_LINES[tone][3]:
            for count in range(3, MAX_RECORDED_COUNT + 1):
                assert (tone, template.format(count=count)) in lines
            assert (tone, template.format(count=MAX_RECORDED_COUNT + 1)) not in lines
    assert not [text for _tone, text in lines if "{" in text]
    assert all(tone in BUILT_IN_PERSONALITIES for tone, _text in lines)
    assert len(library_keys()) == len(lines), "no key collisions"


def test_the_library_size_is_known() -> None:
    """156 lines plus 3 x (3 + 3 x 7) escalation clips per personality; a change here
    means the production library needs re-recording (see docs/VOICE.md)."""
    assert len(library_lines()) == 228


@pytest.mark.parametrize("personality", BUILT_IN_PERSONALITIES)
def test_composed_parts_rebuild_the_text_with_their_tone(personality: Personality) -> None:
    picker = MessagePicker(personality, rng=random.Random(4))
    for count in range(1, 14):
        for kind in DistractionKind:
            message = picker.compose(kind, escalation_level=min(count, 3), count=count)
            assert " ".join(p.text for p in message.parts) == message.text
            assert all(p.tone is personality for p in message.parts)
            assert len(message.parts) == (1 if count == 1 else 2)
            reminder = picker.compose_reminder(kind)
            assert reminder.parts == (SpokenPart(reminder.text, personality),)


def test_every_escalation_up_to_nine_has_a_library_line() -> None:
    keys = library_keys()
    for personality in BUILT_IN_PERSONALITIES:
        picker = MessagePicker(personality, rng=random.Random(1))
        for count in range(2, 20):
            for _ in range(6):
                parts = picker.compose(
                    DistractionKind.INACTIVITY, escalation_level=min(count, 3), count=count
                ).parts
                escalation = parts[1]
                assert escalation.tone is not None
                recorded = clip_key(escalation.tone, escalation.text) in keys
                assert recorded is (count <= MAX_RECORDED_COUNT), (count, escalation.text)


def test_custom_lines_are_never_recorded() -> None:
    custom = CustomMessages(inactivity=(SECRET,))
    picker = MessagePicker(Personality.CUSTOM, custom, rng=random.Random(1))
    message = picker.compose(DistractionKind.INACTIVITY, escalation_level=2, count=2)
    assert message.parts[0] == SpokenPart(SECRET, None)
    assert message.parts[1].tone is F, "Custom escalates in the Friendly tone"
    assert picker.compose_reminder(DistractionKind.INACTIVITY).parts[0].tone is None
    # Without custom lines for the kind, Custom uses Friendly's recorded reminders.
    reminder = picker.compose_reminder(DistractionKind.FOCUS_LOSS)
    assert reminder.parts[0].tone is F


def test_custom_lines_mixed_into_a_built_in_personality_stay_unrecorded() -> None:
    picker = MessagePicker(S, CustomMessages(any_kind=(SECRET,)), rng=random.Random(2))
    tones = {
        p.text: p.tone for _ in range(40) for p in picker.compose(DistractionKind.INACTIVITY).parts
    }
    assert tones[SECRET] is None
    assert {t for text, t in tones.items() if text != SECRET} == {S}


# -- The index ------------------------------------------------------------------------------------


def entry(tone: Personality, line: str, /, **changes: object) -> dict[str, object]:
    key = clip_key(tone, line)
    raw: dict[str, object] = {
        "personality": tone.value,
        "text": line,
        "file": f"{key}.ogg",
        "sha256": "a" * 64,
        "seconds": 3.2,
    }
    raw.update(changes)
    return raw


def index_bytes(*entries: dict[str, object], **top: object) -> bytes:
    raw: dict[str, object] = {"format": 1, "voice": "V", "status": "approved", "clips": entries}
    raw.update(top)
    return json.dumps(raw).encode()


def test_a_valid_index_round_trips() -> None:
    clips = [(F, HELLO, f"{clip_key(F, HELLO)}.ogg", "b" * 64, 2.5)]
    text = build_index("V", "private-prototype", clips)
    index = parse_index(text.encode())
    assert index.voice == "V"
    assert index.status == "private-prototype"
    clip = index.clips[clip_key(F, HELLO)]
    assert (clip.file, clip.sha256, clip.seconds) == (f"{clip.key}.ogg", "b" * 64, 2.5)
    assert index.ignored == 0
    assert index.total == len(library_lines())


@pytest.mark.parametrize(
    "bad",
    [
        {"text": "A line that was edited since it was recorded."},
        {"personality": "custom"},
        {"personality": "grumpy"},
        {"file": "../../outside.ogg"},
        {"file": "/etc/passwd"},
        {"file": "0123456789abcdef0123.ogg"},
        {"file": "notes.txt"},
        {"sha256": "nothex"},
        {"sha256": None},
        {"seconds": 0},
        {"seconds": -1},
        {"seconds": 31},
        {"seconds": True},
        {"seconds": "3"},
        {"text": None},
    ],
)
def test_bad_or_outdated_entries_are_ignored(bad: dict[str, object]) -> None:
    index = parse_index(index_bytes(entry(F, HELLO, **bad), entry(F, AWAY)))
    assert set(index.clips) == {clip_key(F, AWAY)}
    assert index.ignored == 1


def test_a_text_recorded_for_another_personality_is_rejected() -> None:
    """A clip whose key was computed for Friendly can't be claimed by Strict."""
    raw = entry(F, HELLO)
    raw["personality"] = "strict"
    index = parse_index(index_bytes(raw))
    assert index.clips == {}
    assert index.ignored == 1


def test_duplicate_entries_count_once() -> None:
    index = parse_index(index_bytes(entry(F, HELLO), entry(F, HELLO)))
    assert len(index.clips) == 1
    assert index.ignored == 1


@pytest.mark.parametrize(
    "data",
    [
        b"not json",
        b"\xff\xfe",
        b"[]",
        index_bytes(format=2),
        index_bytes(clips="nope"),
        b" " * 1_000_001,
    ],
)
def test_an_unusable_index_is_an_error(data: bytes) -> None:
    with pytest.raises(ValueError, match="voice index"):
        parse_index(data)


# -- Planning -------------------------------------------------------------------------------------


def test_plans() -> None:
    hello = SpokenPart(HELLO, F)
    escalate = SpokenPart(ESCALATE_3, F)
    beyond = SpokenPart(ESCALATION_LINES[F][3][0].format(count=12), F)
    recorded = {clip_key(F, HELLO), clip_key(F, ESCALATE_3)}
    text = f"{HELLO} {ESCALATE_3}"
    assert plan_speech(HELLO, (), recorded) == (SaySystem(HELLO),)
    assert plan_speech(HELLO, (hello,), recorded) == (PlayClip(clip_key(F, HELLO)),)
    assert plan_speech(text, (hello, escalate), recorded) == (
        PlayClip(clip_key(F, HELLO)),
        PlayClip(clip_key(F, ESCALATE_3)),
    )
    # The escalation isn't recorded (count 12): system voice for it, never dropped.
    assert plan_speech(f"{HELLO} {beyond.text}", (hello, beyond), recorded) == (
        PlayClip(clip_key(F, HELLO)),
        SaySystem(beyond.text),
    )
    # Unrecorded or custom main message: the whole message with the system voice.
    away = f"{AWAY} {ESCALATE_3}"
    assert plan_speech(away, (SpokenPart(AWAY, F), escalate), recorded) == (SaySystem(away),)
    assert plan_speech(SECRET, (SpokenPart(SECRET, None),), recorded) == (SaySystem(SECRET),)


# -- The voice channel ----------------------------------------------------------------------------


class Rig:
    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        tmp_path: Path,
        lines: tuple[tuple[Personality, str], ...] = ((F, HELLO), (F, ESCALATE_2), (F, ESCALATE_3)),
        *,
        installed: bool = True,
        player_unavailable: bool = False,
        voice_type: VoiceType = VoiceType.NATURAL,
    ) -> None:
        FakeAnki(monkeypatch, {"enabled": True})  # installs the fake QtTextToSpeech
        self.clock = FakeClock()
        self.timers = FakeTimerFactory()
        self.folder = tmp_path / "voices" / "natural"
        self.paths = install_voice(self.folder, lines) if installed else {}
        self.system = QtSpeaker(None, 0.8, logging.getLogger("test.speaker"), self.clock)
        self.channel: VoiceChannel = make_channel(
            self.system,
            self.folder,
            timers=self.timers,
            clock=self.clock,
            voice_type=voice_type,
            player_unavailable=player_unavailable,
        )

    @property
    def player(self) -> FakeClipPlayer:
        assert FakeClipPlayer.instances, "no player was created"
        return FakeClipPlayer.instances[-1]

    @property
    def tts(self) -> FakeTextToSpeech:
        return FakeTextToSpeech.instances[-1]

    def say(self, *parts: SpokenPart, tag: str = "intervention") -> bool:
        text = " ".join(p.text for p in parts)
        return self.channel.speak(text, parts=parts, tag=tag)


def test_a_recorded_line_plays_its_recording(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig = Rig(monkeypatch, tmp_path)
    assert rig.say(SpokenPart(HELLO, F))
    assert rig.player.played == [(rig.paths[clip_key(F, HELLO)], 0.8)]
    assert rig.channel.is_speaking()
    assert FakeTextToSpeech.instances == [] or rig.tts.spoken == []
    rig.player.finish()
    assert not rig.channel.is_speaking()
    assert rig.timers.running == [], "deadline timer released"


def test_the_volume_applies_to_recordings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    rig = Rig(monkeypatch, tmp_path)
    rig.channel.volume = 0.3
    rig.say(SpokenPart(HELLO, F))
    assert rig.player.played[-1][1] == 0.3
    rig.player.finish()
    rig.channel.speak(HELLO, parts=(SpokenPart(HELLO, F),), volume=0.55, tag="preview")
    assert rig.player.played[-1][1] == 0.55


def test_the_system_voice_is_used_when_chosen(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig = Rig(monkeypatch, tmp_path, voice_type=VoiceType.SYSTEM)
    assert rig.say(SpokenPart(HELLO, F))
    assert rig.tts.spoken == [HELLO]
    assert FakeClipPlayer.instances == [], "Qt Multimedia isn't even loaded"


def test_custom_and_unrecorded_messages_use_the_system_voice(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, log: pytest.LogCaptureFixture
) -> None:
    rig = Rig(monkeypatch, tmp_path)
    assert rig.say(SpokenPart(SECRET, None))
    assert rig.tts.spoken == [SECRET]
    rig.tts.finish()
    assert rig.say(SpokenPart(AWAY, F), SpokenPart(ESCALATE_2, F))
    assert rig.tts.spoken[-1] == f"{AWAY} {ESCALATE_2}", "whole message, one voice"
    assert FakeClipPlayer.instances == [] or rig.player.played == []
    assert "Krebs" not in log.text


def test_main_and_escalation_recordings_play_back_to_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig = Rig(monkeypatch, tmp_path)
    assert rig.say(SpokenPart(HELLO, F), SpokenPart(ESCALATE_3, F))
    assert [p.name for p, _v in rig.player.played] == [f"{clip_key(F, HELLO)}.wav"]
    assert not rig.channel.speak("next", parts=()), "busy between the two clips"
    rig.player.finish()
    assert [p.name for p, _v in rig.player.played][-1] == f"{clip_key(F, ESCALATE_3)}.wav"
    assert rig.channel.is_speaking()
    rig.player.finish()
    assert not rig.channel.is_speaking()


def test_an_unrecorded_escalation_count_uses_the_system_voice(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Never omitted: the escalation part follows the recording in the system voice."""
    rig = Rig(monkeypatch, tmp_path)
    beyond = ESCALATION_LINES[F][3][0].format(count=MAX_RECORDED_COUNT + 3)
    assert rig.say(SpokenPart(HELLO, F), SpokenPart(beyond, F))
    assert len(rig.player.played) == 1
    rig.player.finish()
    assert rig.tts.spoken == [beyond]
    assert rig.channel.is_speaking(), "busy until the system voice finishes"
    rig.tts.finish()
    assert not rig.channel.is_speaking()


def test_nothing_overlaps(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """FakeClipPlayer fails the test if a clip starts during a clip or system speech."""
    rig = Rig(monkeypatch, tmp_path)
    assert rig.say(SpokenPart(HELLO, F))
    for _ in range(5):  # rapid consecutive interventions
        assert not rig.say(SpokenPart(HELLO, F))
        assert not rig.say(SpokenPart(SECRET, None))
    assert len(rig.player.played) == 1
    rig.player.finish()
    assert rig.say(SpokenPart(SECRET, None))
    assert not rig.say(SpokenPart(HELLO, F)), "a recording waits for system speech"
    rig.tts.finish()
    assert rig.say(SpokenPart(HELLO, F))


@pytest.mark.parametrize("damage", ["missing", "corrupted", "symlink", "oversized"])
def test_a_damaged_recording_falls_back_to_the_system_voice(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, log: pytest.LogCaptureFixture, damage: str
) -> None:
    rig = Rig(monkeypatch, tmp_path)
    path = rig.paths[clip_key(F, HELLO)]
    if damage == "missing":
        path.unlink()
    elif damage == "corrupted":
        path.write_bytes(path.read_bytes()[:-10] + b"\x00" * 10)
    elif damage == "symlink":
        outside = tmp_path / "outside.wav"
        outside.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(outside)
    else:
        path.write_bytes(b"\x00" * 2_100_000)
    assert rig.say(SpokenPart(HELLO, F), SpokenPart(ESCALATE_2, F))
    assert rig.tts.spoken == [f"{HELLO} {ESCALATE_2}"]
    assert rig.player.played == []
    assert "integrity check" in log.text
    assert not rig.channel.has_recording((SpokenPart(HELLO, F),)), "not tried again"
    assert rig.channel.natural_status().recorded == 2


@pytest.mark.parametrize("kind", ["FormatError", "ResourceError", "InvalidMedia"])
def test_a_recording_that_cant_be_decoded_falls_back(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, log: pytest.LogCaptureFixture, kind: str
) -> None:
    """Unsupported codec or corrupted audio the checksum can't catch (Qt reports it)."""
    rig = Rig(monkeypatch, tmp_path)
    rig.say(SpokenPart(HELLO, F), SpokenPart(ESCALATE_2, F))
    rig.player.error(kind)
    assert rig.tts.spoken == [f"{HELLO} {ESCALATE_2}"], "the rest of the message, system voice"
    assert rig.player.playing is None
    assert f"couldn't be played ({kind})" in log.text
    rig.player.error(kind)  # a late duplicate signal changes nothing
    assert len(rig.tts.spoken) == 1


def test_repeated_playback_failures_turn_recordings_off(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, log: pytest.LogCaptureFixture
) -> None:
    rig = Rig(monkeypatch, tmp_path)
    lines = [HELLO, ESCALATE_2, ESCALATE_3]
    for text in lines[:MAX_CONSECUTIVE_FAILURES]:
        rig.say(SpokenPart(text, F))
        rig.player.error("FormatError")
        rig.tts.finish()
    status = rig.channel.natural_status()
    assert not status.available
    assert status.reason == "recordings couldn't be played on this system"
    assert "Natural voice turned off" in log.text
    played = len(rig.player.played)
    rig.say(SpokenPart(lines[-1], F))
    assert len(rig.player.played) == played
    assert rig.tts.spoken[-1] == lines[-1]


def test_a_success_resets_the_failure_count(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig = Rig(monkeypatch, tmp_path)
    rig.say(SpokenPart(HELLO, F))
    rig.player.error("FormatError")
    rig.tts.finish()
    rig.say(SpokenPart(ESCALATE_2, F))
    rig.player.finish()
    rig.say(SpokenPart(ESCALATE_3, F))
    rig.player.error("FormatError")
    assert rig.channel.natural_status().reason is None


def test_starting_playback_can_fail(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    rig = Rig(monkeypatch, tmp_path)
    rig.channel.prepare()
    rig.player.fail_play = RuntimeError("no audio device")
    assert rig.say(SpokenPart(HELLO, F))
    assert rig.tts.spoken == [HELLO]


def test_without_qt_multimedia_the_system_voice_is_used(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, log: pytest.LogCaptureFixture
) -> None:
    rig = Rig(monkeypatch, tmp_path, player_unavailable=True)
    assert rig.say(SpokenPart(HELLO, F))
    assert rig.tts.spoken == [HELLO]
    status = rig.channel.natural_status()
    assert not status.available
    assert status.reason == "Qt Multimedia isn't available in this Anki"
    assert log.text.count("Natural voice unavailable") == 1
    rig.tts.finish()
    rig.say(SpokenPart(HELLO, F))
    assert log.text.count("Natural voice unavailable") == 1, "reported once"


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        ("none", "the natural voice isn't installed"),
        ("empty", "no usable recordings are installed"),
        ("invalid", "its recordings index is invalid"),
        ("unreadable", "its recordings couldn't be read"),
    ],
)
def test_without_recordings_the_system_voice_is_used(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, setup: str, reason: str
) -> None:
    rig = Rig(monkeypatch, tmp_path, installed=setup == "empty", lines=())
    if setup == "invalid":
        rig.folder.mkdir(parents=True)
        (rig.folder / "index.json").write_text("{", encoding="utf-8")
    elif setup == "unreadable":
        rig.folder.mkdir(parents=True)
        (rig.folder / "index.json").write_bytes(b" " * 1_000_001)  # over the size limit
    status = rig.channel.natural_status()
    assert not status.available
    assert status.reason == reason
    assert rig.say(SpokenPart(HELLO, F))
    assert rig.tts.spoken == [HELLO]
    assert not rig.channel.has_recording((SpokenPart(HELLO, F),))


def test_no_folder_at_all(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeAnki(monkeypatch, {"enabled": True})
    system = QtSpeaker(None, 0.8, logging.getLogger("t"), FakeClock())
    channel: VoiceChannel = make_channel(system, None, voice_type=VoiceType.NATURAL)
    assert channel.natural_status().reason == "the natural voice isn't installed"
    assert channel.speak(HELLO, parts=(SpokenPart(HELLO, F),))


def test_status_reports_coverage(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    rig = Rig(monkeypatch, tmp_path)
    status = rig.channel.natural_status()
    assert status.available
    assert (status.recorded, status.total) == (3, len(library_lines()))
    assert status.status == "private-prototype"
    assert status.voice == "Test tone voice"


def test_an_unreported_end_is_assumed_at_the_deadline_and_stopped_before_the_next(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig = Rig(monkeypatch, tmp_path)
    rig.say(SpokenPart(HELLO, F), SpokenPart(ESCALATE_2, F))
    timers = rig.timers.running
    assert [t.interval_ms for t in timers] == [round((2.0 + CLIP_END_MARGIN_SECONDS) * 1000)]
    stops = rig.player.stops
    rig.clock.advance(2.0 + CLIP_END_MARGIN_SECONDS)
    timers[0].fire()  # EndOfMedia never came
    assert rig.player.stops == stops + 1, "the unconfirmed clip is stopped first"
    assert rig.player.played[-1][0].name == f"{clip_key(F, ESCALATE_2)}.wav"


def test_the_deadline_also_holds_without_the_timer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """E.g. a progress dialog delays Anki's timers: asking whether it's busy is enough."""
    rig = Rig(monkeypatch, tmp_path)
    rig.say(SpokenPart(HELLO, F))
    rig.clock.advance(1.0)
    assert rig.channel.is_speaking()
    rig.clock.advance(2.0 + CLIP_END_MARGIN_SECONDS)
    assert not rig.channel.is_speaking()
    assert rig.say(SpokenPart(ESCALATE_2, F))
    assert rig.player.stops >= 1


def test_a_clip_past_its_deadline_is_stopped_before_system_speech(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The deadline is an assumption, not a report: the clip may still be audible, so it's
    stopped before the system voice says the unrecorded escalation part."""
    rig = Rig(monkeypatch, tmp_path)
    beyond = ESCALATION_LINES[F][3][0].format(count=MAX_RECORDED_COUNT + 3)
    rig.say(SpokenPart(HELLO, F), SpokenPart(beyond, F))
    rig.clock.advance(2.0 + CLIP_END_MARGIN_SECONDS)
    rig.timers.running[0].fire()  # EndOfMedia never came
    assert rig.player.playing is None
    assert rig.tts.spoken == [beyond]


def test_a_late_deadline_for_an_earlier_clip_is_ignored(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Anki retries a single-shot timer that fired during a progress window, and stopping
    the timer can't cancel the retry: it must not end the clip playing by then."""
    rig = Rig(monkeypatch, tmp_path)
    rig.say(SpokenPart(HELLO, F), SpokenPart(ESCALATE_2, F))
    first_deadline = rig.timers.running[0]
    rig.player.finish()  # the escalation clip starts, with its own deadline
    second = rig.player.playing
    assert second is not None
    assert second.name == f"{clip_key(F, ESCALATE_2)}.wav"
    first_deadline.fire_late()
    assert rig.player.playing == second, "the escalation clip isn't cut off"
    assert rig.channel.is_speaking()
    assert not rig.say(SpokenPart(SECRET, None)), "nothing starts over it"
    rig.player.finish()
    assert not rig.channel.is_speaking()


def test_an_unconfirmed_system_utterance_is_stopped_before_a_recording(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An engine that never reports the end (as headless): when the estimate runs out it
    may still be talking, so it's stopped before a recording plays."""
    rig = Rig(monkeypatch, tmp_path)
    FakeTextToSpeech.reports_state = False
    assert rig.say(SpokenPart(SECRET, None))
    rig.clock.advance(60.0)  # past any estimate; the fake engine is still "playing"
    assert not rig.channel.is_speaking()
    assert rig.say(SpokenPart(HELLO, F))
    assert not rig.tts.playing
    assert rig.player.playing is not None


def test_card_audio_after_a_deadline_starts_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Card audio began after a clip's deadline passed but before the timer ran (a busy
    UI): the channel stops, and never moves on to the message's next part."""
    rig = Rig(monkeypatch, tmp_path)
    beyond = ESCALATION_LINES[F][3][0].format(count=MAX_RECORDED_COUNT + 3)
    rig.say(SpokenPart(HELLO, F), SpokenPart(ESCALATE_2, F))
    rig.clock.advance(2.0 + CLIP_END_MARGIN_SECONDS)
    rig.channel.on_card_audio_started()
    assert [p.name for p, _v in rig.player.played] == [f"{clip_key(F, HELLO)}.wav"]
    assert rig.player.playing is None
    assert not rig.channel.is_speaking()
    rig.say(SpokenPart(HELLO, F), SpokenPart(beyond, F))
    rig.clock.advance(2.0 + CLIP_END_MARGIN_SECONDS)
    rig.channel.on_card_audio_started()
    assert FakeTextToSpeech.instances == [] or rig.tts.spoken == []
    for timer in rig.timers.timers:
        timer.fire_late()  # stale deadlines, even retried, restart nothing
    assert rig.player.playing is None
    assert FakeTextToSpeech.instances == [] or rig.tts.spoken == []


def test_stop_with_a_tag_only_stops_that_message(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig = Rig(monkeypatch, tmp_path)
    rig.say(SpokenPart(HELLO, F))
    rig.channel.stop("preview")
    assert rig.player.playing is not None, "a live message isn't cut off by closing Settings"
    rig.channel.stop("intervention")
    assert rig.player.playing is None
    assert not rig.channel.is_speaking()
    rig.say(SpokenPart(HELLO, F), SpokenPart(ESCALATE_2, F), tag="preview")
    rig.channel.stop("preview")
    assert rig.player.playing is None
    assert len(rig.player.played) == 2, "the rest of a stopped message never plays"


def test_card_audio_stops_our_voice(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, log: pytest.LogCaptureFixture
) -> None:
    rig = Rig(monkeypatch, tmp_path)
    rig.channel.on_card_audio_started()
    assert "Card audio started" not in log.text, "nothing to stop"
    rig.say(SpokenPart(HELLO, F), SpokenPart(ESCALATE_2, F))
    rig.channel.on_card_audio_started()
    assert rig.player.playing is None
    assert not rig.channel.is_speaking()
    assert "Card audio started; stopped Anki Bully's voice." in log.text
    rig.say(SpokenPart(SECRET, None))
    rig.channel.on_card_audio_started()
    assert not rig.tts.playing


def test_switching_backends_between_messages(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig = Rig(monkeypatch, tmp_path)
    rig.say(SpokenPart(HELLO, F))
    rig.channel.voice_type = VoiceType.SYSTEM
    assert not rig.say(SpokenPart(HELLO, F)), "still busy with the recording"
    rig.player.finish()
    assert rig.say(SpokenPart(HELLO, F))
    assert rig.tts.spoken == [HELLO]
    rig.tts.finish()
    rig.channel.voice_type = VoiceType.NATURAL
    assert rig.say(SpokenPart(HELLO, F))
    assert len(rig.player.played) == 2
    # A preview of an unsaved choice overrides the saved one.
    rig.player.finish()
    rig.channel.speak(HELLO, parts=(SpokenPart(HELLO, F),), voice_type=VoiceType.SYSTEM)
    assert rig.tts.spoken == [HELLO, HELLO]


def test_release_and_shutdown(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    rig = Rig(monkeypatch, tmp_path)
    rig.say(SpokenPart(HELLO, F))
    first = rig.player
    rig.channel.release_files()  # an add-on update is about to replace files
    assert first.shut_down
    assert first.playing is None
    assert not rig.channel.is_speaking()
    assert rig.say(SpokenPart(HELLO, F))
    second = rig.player
    assert second is not first, "recreated on demand"
    rig.channel.shutdown()
    assert second.shut_down
    assert rig.timers.running == []
    assert rig.say(SpokenPart(SECRET, None)), "usable again after shutdown (setup recreates it)"
    engine = rig.tts
    rig.channel.shutdown()
    assert engine.deleted


def test_prepare_loads_the_player_only_when_needed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rig = Rig(monkeypatch, tmp_path, voice_type=VoiceType.SYSTEM)
    rig.channel.prepare()
    assert FakeClipPlayer.instances == []
    rig.channel.voice_type = VoiceType.NATURAL
    rig.channel.prepare()
    assert len(FakeClipPlayer.instances) == 1
    rig.channel.prepare()
    assert len(FakeClipPlayer.instances) == 1


def test_logs_never_contain_message_text(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, log: pytest.LogCaptureFixture
) -> None:
    rig = Rig(monkeypatch, tmp_path)
    rig.say(SpokenPart(HELLO, F), SpokenPart(ESCALATE_2, F))
    rig.player.error("FormatError")
    rig.tts.finish()
    rig.say(SpokenPart(SECRET, None))
    for text in (HELLO, ESCALATE_2, SECRET):
        assert text not in log.text


def test_the_opus_test_tone_is_intact() -> None:
    """The embedded Ogg Opus fixture (a synthetic sine tone) decodes to the bytes it
    was made as; the Qt tests decode and play it on every CI platform."""
    import hashlib

    from tests.voice_fixtures import TONE_OPUS_SHA256, tone_opus

    data = tone_opus()
    assert hashlib.sha256(data).hexdigest() == TONE_OPUS_SHA256
    assert data.startswith(b"OggS")
    assert b"OpusHead" in data[:64]
    assert len(data) < 2_000
