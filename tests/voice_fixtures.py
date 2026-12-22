"""Synthetic natural-voice installs for tests: generated tones, never speech.

No real or AI-generated recordings are used in tests. A "recording" here is
a short sine tone written with the standard ``wave`` module, so playback
code can be exercised (and real Qt Multimedia can decode it) without any
voice asset.
"""

from __future__ import annotations

import hashlib
import io
import math
import struct
import wave
from collections.abc import Iterable
from pathlib import Path

from anki_bully.core.messages import Personality
from anki_bully.core.voice import build_index, clip_key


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
) -> dict[str, Path]:
    """Write ``index.json`` and one clip per line. Returns key -> clip path."""
    folder.mkdir(parents=True, exist_ok=True)
    data = audio if audio is not None else tone_wav()
    entries = []
    paths: dict[str, Path] = {}
    for tone, text in lines:
        key = clip_key(tone, text)
        name = f"{key}.wav"
        (folder / name).write_bytes(data)
        entries.append((tone, text, name, hashlib.sha256(data).hexdigest(), seconds))
        paths[key] = folder / name
    (folder / "index.json").write_text(
        build_index("Test tone voice", status, entries), encoding="utf-8"
    )
    return paths
