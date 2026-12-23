"""Synthetic natural-voice installs for tests: generated tones, never speech.

No real or AI-generated recordings are used in tests. A "recording" here is
a short sine tone written with the standard ``wave`` module, so playback
code can be exercised (and real Qt Multimedia can decode it) without any
voice asset. ``tone_opus`` is the same kind of tone in the shipping format
(Ogg Opus), which the standard library can't encode, so its bytes are kept
here rather than as an audio file.
"""

from __future__ import annotations

import base64
import hashlib
import io
import math
import struct
import wave
from collections.abc import Iterable
from pathlib import Path

from anki_bully.core.messages import Personality
from anki_bully.core.voice import build_index, clip_key


class AudioOutputDidNotStart(UserWarning):
    """The operating system never started audio output for a valid clip, so playing to
    the end couldn't be verified on that run (shown in the test summary, never an error)."""


def tone_wav(seconds: float = 0.2, frequency: float = 440.0, rate: int = 8000) -> bytes:
    """A mono 16-bit PCM sine tone."""
    frames = int(seconds * rate)
    samples = (int(3000 * math.sin(2 * math.pi * frequency * i / rate)) for i in range(frames))
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(b"".join(struct.pack("<h", s) for s in samples))
    return buffer.getvalue()


# 0.4 s, 440 Hz sine, mono, 48 kHz Ogg Opus (19,200 samples), made with
# soundfile 0.14.0 / libsndfile 1.2.2: sf.write(buf, 0.3 * sin(2 pi 440 t), 48000,
# format="OGG", subtype="OPUS", compression_level=1.0). A synthetic tone, not speech.
_TONE_OPUS = (
    "T2dnUwACAAAAAAAAAAC0yvhKAAAAAJXoftEBE09wdXNIZWFkAQE4AYC7AAAAAABPZ2dTAAAAAAAAAAAAALTK"
    "+EoBAAAAIo2b5QT///8aT3B1c1RhZ3MLAAAAbGlib3B1cyAxLjQAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABPZ2dTAAQ4TAAAAAAA"
    "ALTK+EoCAAAAJN1lYxUNFxEPEw8PEA4QERQTEBIREBUPEQoIhFZe48IgaDQeqk3oCK+YHYqYLl9vBcxG+B4v"
    "qLyogjQECxAIp89K+v7iyMiZMcOHeCemRAinz0r69PRufC5XliTNUAinz0r6/uLJGXVpXIqJOBsu/twIqZYq"
    "Mlk+tYewiMGPDUAIqYIK+v7i1HWRsqNGCYAIqYIK+vpnKIi8TGltTJAECKmCCvr+4sYck0MIIYAIqYIK+vpn"
    "KOLU6ydU20UeCKl1IvsyoLHWyp4o7u7o4TQIqYIJBPq1pXkefh2PzBincTyxwAipggr6/uLJO/jkQ0AD5s0a"
    "icQIqXUi+zKhAyoxWSiyEafYCKmCCvr+4skZsb+oHmWT8IWwCKl1IvsyoQj3LEvc5ynCRYAIqYIK+v7ixiQO"
    "Yc/ya4WACKmCCvr+4sk7+ts2fz3Gyhg4B6aACKl1IvsyoSV/YDBCkE+6CKmCCvr+4sk76HaU8kVI54wAvQcm"
    "51EzhhbA"
)
TONE_OPUS_SECONDS = 0.4
TONE_OPUS_SHA256 = "e53978f2806dfa8a8e1fbfb41a787c2784124e48d5e0b8e2bdda05eb351f9a2e"


def tone_opus() -> bytes:
    """A 0.4 s synthetic sine tone as Ogg Opus, the format recordings ship in."""
    return base64.b64decode("".join(_TONE_OPUS))


def unsupported_wav() -> bytes:
    """A RIFF/WAVE file whose format code (0x1234) no decoder supports."""
    data = b"\x00" * 1600
    fmt = struct.pack("<HHIIHH", 0x1234, 1, 8000, 16000, 2, 16)
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", len(body)) + body


def install_voice(
    folder: Path,
    lines: Iterable[tuple[Personality, str]],
    *,
    status: str = "private-prototype",
    audio: bytes | None = None,
    seconds: float = 2.0,
    suffix: str = ".wav",
) -> dict[str, Path]:
    """Write ``index.json`` and one clip per line. Returns key -> clip path."""
    folder.mkdir(parents=True, exist_ok=True)
    data = audio if audio is not None else tone_wav()
    entries = []
    paths: dict[str, Path] = {}
    for tone, text in lines:
        key = clip_key(tone, text)
        name = f"{key}{suffix}"
        (folder / name).write_bytes(data)
        entries.append((tone, text, name, hashlib.sha256(data).hexdigest(), seconds))
        paths[key] = folder / name
    (folder / "index.json").write_text(
        build_index("Test tone voice", status, entries), encoding="utf-8"
    )
    return paths
