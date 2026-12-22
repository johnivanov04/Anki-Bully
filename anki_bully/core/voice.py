"""Natural voice: which built-in lines can be pre-recorded, and how a message is spoken.

Pure Python (no Qt, no files). :mod:`..integration.voice` plays the result.

**Keys.** Messages have no IDs: the text is the identity. A recording's key
is a hash of the personality and the exact text it says, so

- keys are stable when lines are reordered,
- the same words in two personalities are two recordings (different delivery),
- and an edited line gets a new key: an old recording can never play for new
  text. It simply has no recording until one is made.

**Escalation lines** contain ``{count}``. Level 2 lines are only used for the
second incident (count 2) and level 3 lines for the third and later, so the
library holds level 2 lines with count 2 and level 3 lines with counts 3 to
:data:`MAX_RECORDED_COUNT`. Above that, the escalation part uses the system
voice: it's never dropped.

**Planning.** :func:`plan_speech` turns a message's spoken parts into
segments: recordings where every needed one exists, otherwise system speech.
If the main message has no recording (the user's own text, or a line not yet
recorded), the whole message uses the system voice, so a sentence is never
split between two voices except for an unrecorded escalation count.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .messages import (
    BUILT_IN_PERSONALITIES,
    ESCALATION_LINES,
    GENERIC_MESSAGES,
    GENERIC_REMINDERS,
    MAX_ESCALATION_LEVEL,
    MESSAGES,
    REMINDER_MESSAGES,
    Personality,
    SpokenPart,
)


class VoiceType(StrEnum):
    SYSTEM = "system"
    """The computer's own offline text-to-speech (every message)."""
    NATURAL = "natural"
    """Bundled AI-generated recordings of built-in lines, with system speech for the rest."""


VOICE_TYPE_LABELS: Mapping[VoiceType, str] = {
    VoiceType.NATURAL: "Natural voice (AI-generated)",
    VoiceType.SYSTEM: "System voice",
}

NATURAL_VOICE_FOLDER = "natural"
"""``voices/<folder>`` inside the add-on: the one natural voice (Phase 5.2B)."""
INDEX_FILE = "index.json"
INDEX_FORMAT = 1
KEY_LENGTH = 20
"""Hex digits of the SHA-256 kept in a key (80 bits)."""
MAX_RECORDED_COUNT = 9
"""Escalation counts above this use the system voice for the escalation part."""
AUDIO_SUFFIXES = (".ogg", ".mp3", ".wav")
MAX_CLIP_SECONDS = 30.0
MAX_INDEX_BYTES = 1_000_000
MAX_CLIP_BYTES = 2_000_000

_FILE_NAME = re.compile(rf"^([0-9a-f]{{{KEY_LENGTH}}})(\.(?:ogg|mp3|wav))$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def clip_key(tone: Personality, text: str) -> str:
    """The recording key of ``text`` spoken in ``tone``."""
    digest = hashlib.sha256(f"{tone.value}\0{text}".encode()).hexdigest()
    return digest[:KEY_LENGTH]


def escalation_counts(level: int) -> range:
    """The counts a level's escalation lines are recorded with."""
    if level == 2:
        return range(2, 3)
    return range(MAX_ESCALATION_LEVEL, MAX_RECORDED_COUNT + 1)


def library_lines() -> tuple[tuple[Personality, str], ...]:
    """Every line a complete natural-voice library records, in a stable order."""
    lines: dict[tuple[Personality, str], None] = {}
    for tone in BUILT_IN_PERSONALITIES:
        for pool in (*MESSAGES[tone].values(), GENERIC_MESSAGES[tone]):
            lines.update(((tone, text), None) for text in pool)
        for pool in (*REMINDER_MESSAGES[tone].values(), GENERIC_REMINDERS[tone]):
            lines.update(((tone, text), None) for text in pool)
        for level, templates in sorted(ESCALATION_LINES[tone].items()):
            for template in templates:
                for count in escalation_counts(level):
                    lines[(tone, template.format(count=count))] = None
    return tuple(lines)


def library_keys() -> dict[str, tuple[Personality, str]]:
    return {clip_key(tone, text): (tone, text) for tone, text in library_lines()}


# -- The index shipped next to the recordings -------------------------------------------------


@dataclass(frozen=True)
class Clip:
    key: str
    file: str
    """File name in the voice folder (``<key>.ogg``); never a path."""
    sha256: str
    seconds: float


@dataclass(frozen=True)
class VoiceIndex:
    voice: str
    """Human-readable name of the voice, for Settings and the log."""
    status: str
    """``private-prototype`` (local development only) or ``approved``."""
    clips: Mapping[str, Clip]
    """Usable recordings of current library lines, by key."""
    ignored: int = 0
    """Index entries for lines that are no longer in the library (stale) or invalid."""

    @property
    def total(self) -> int:
        return len(library_lines())


def parse_index(data: bytes) -> VoiceIndex:
    """Validate an ``index.json``. Raises :class:`ValueError` if it can't be used at all.

    Single bad entries are skipped and counted in ``ignored``: an entry whose
    personality and text aren't a current library line (an edited or removed
    line), whose file name isn't ``<key>`` plus an audio suffix, or whose
    checksum or length is malformed.
    """
    if len(data) > MAX_INDEX_BYTES:
        raise ValueError("the voice index is too large")
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("the voice index isn't valid JSON") from exc
    if not isinstance(raw, dict) or raw.get("format") != INDEX_FORMAT:
        raise ValueError("the voice index has an unsupported format")
    entries = raw.get("clips")
    if not isinstance(entries, list):
        raise ValueError("the voice index has no clip list")
    voice = raw.get("voice")
    status = raw.get("status")
    known = library_keys()
    clips: dict[str, Clip] = {}
    ignored = 0
    for entry in entries:
        clip = _parse_clip(entry, known)
        if clip is None or clip.key in clips:
            ignored += 1
        else:
            clips[clip.key] = clip
    return VoiceIndex(
        voice=voice if isinstance(voice, str) and voice else "Natural voice",
        status=status if isinstance(status, str) else "unknown",
        clips=clips,
        ignored=ignored,
    )


def _parse_clip(entry: Any, known: Mapping[str, tuple[Personality, str]]) -> Clip | None:
    if not isinstance(entry, dict):
        return None
    personality, text, file, digest, seconds = (
        entry.get(name) for name in ("personality", "text", "file", "sha256", "seconds")
    )
    if not (isinstance(personality, str) and isinstance(text, str)):
        return None
    try:
        tone = Personality(personality)
    except ValueError:
        return None
    key = clip_key(tone, text)
    if known.get(key) != (tone, text):
        return None  # not a current built-in line: stale or foreign
    if not isinstance(file, str):
        return None
    match = _FILE_NAME.match(file)
    if match is None or match.group(1) != key:
        return None
    if not (isinstance(digest, str) and _SHA256.match(digest)):
        return None
    if isinstance(seconds, bool) or not isinstance(seconds, int | float):
        return None
    if not 0 < seconds <= MAX_CLIP_SECONDS:
        return None
    return Clip(key, file, digest, float(seconds))


def build_index(
    voice: str, status: str, clips: Sequence[tuple[Personality, str, str, str, float]]
) -> str:
    """An ``index.json`` for ``(personality, text, file, sha256, seconds)`` entries."""
    entries = [
        {"personality": tone.value, "text": text, "file": file, "sha256": digest, "seconds": secs}
        for tone, text, file, digest, secs in clips
    ]
    raw = {"format": INDEX_FORMAT, "voice": voice, "status": status, "clips": entries}
    return json.dumps(raw, indent=1, ensure_ascii=False) + "\n"


@dataclass(frozen=True)
class NaturalVoiceStatus:
    """What Settings says about the natural voice."""

    available: bool
    voice: str = "Natural voice"
    status: str = ""
    """``private-prototype`` or ``approved`` (from the index)."""
    recorded: int = 0
    total: int = 0
    reason: str | None = None
    """Why it's unavailable, or ``None``."""


# -- Planning one message ---------------------------------------------------------------------


@dataclass(frozen=True)
class PlayClip:
    key: str


@dataclass(frozen=True)
class SaySystem:
    text: str


Segment = PlayClip | SaySystem


def plan_speech(
    text: str, parts: Sequence[SpokenPart], recorded: Collection[str]
) -> tuple[Segment, ...]:
    """How to speak a message: recordings in ``recorded`` (keys), system speech otherwise.

    - No parts, the user's own main message, or an unrecorded main message:
      the whole ``text`` with the system voice.
    - Otherwise the main recording, then each later part as a recording if
      there is one, else with the system voice. Once the system voice is
      needed, the rest of the message stays with it (never back to a clip).
    """
    if not parts:
        return (SaySystem(text),)
    segments: list[Segment] = []
    for index, part in enumerate(parts):
        key = clip_key(part.tone, part.text) if part.tone is not None else None
        if key is None or key not in recorded:
            if index == 0:
                return (SaySystem(text),)
            rest = " ".join(p.text for p in parts[index:])
            segments.append(SaySystem(rest))
            break
        segments.append(PlayClip(key))
    return tuple(segments)


def coverage(index: VoiceIndex) -> tuple[int, int]:
    """``(recorded, total)`` current library lines."""
    return len(index.clips), index.total


def iter_missing(index: VoiceIndex) -> Iterator[tuple[Personality, str]]:
    for tone, text in library_lines():
        if clip_key(tone, text) not in index.clips:
            yield tone, text
