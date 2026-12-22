"""Install (or remove) the private natural-voice prototype recordings for local testing.

    python tools/voices/install_private_voice.py            # from ./voice-lab
    python tools/voices/install_private_voice.py --take plain
    python tools/voices/install_private_voice.py --remove

Copies the Chatterbox Turbo prototype clips (``voice-lab/out/opus/turbo``) whose
transcripts matched their script word for word into ``anki_bully/voices/natural``,
named by their recording key, and writes an ``index.json`` marked
``"status": "private-prototype"``. With the add-on folder symlinked into Anki,
the natural voice then plays those lines; every other line uses the system
voice.

These recordings are **private**: ``anki_bully/voices/`` is ignored by Git, and
``tools/package_addon.py`` never packages a voice that isn't approved (see
``docs/VOICE.md``). Nothing here is generated: the clips come from the voice lab.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import runpy
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from anki_bully.core.messages import Personality  # noqa: E402
from anki_bully.core.voice import (  # noqa: E402
    INDEX_FILE,
    NATURAL_VOICE_FOLDER,
    build_index,
    clip_key,
    library_keys,
    parse_index,
)

DEST = REPO / "anki_bully" / "voices" / NATURAL_VOICE_FOLDER
LAB_VOICE = "turbo"
VOICE_NAME = "Chatterbox Turbo built-in voice (AI-generated)"
STATUS = "private-prototype"
COUNT_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}


def _clear(dest: Path) -> None:
    """Remove a previous install: only the index and the audio files it may have made."""
    if not dest.is_dir():
        return
    for path in dest.iterdir():
        if path.name == INDEX_FILE or path.suffix in (".ogg", ".mp3", ".wav"):
            path.unlink()
    if not any(dest.iterdir()):
        dest.rmdir()
    voices = dest.parent
    if voices.is_dir() and not any(voices.iterdir()):
        voices.rmdir()


def install(lab: Path, take: str | None) -> int:
    samples = runpy.run_path(str(lab / "scripts.py"))["SAMPLES"]
    clips = json.loads((lab / "out" / "clips.json").read_text(encoding="utf-8"))
    by_sample = {}
    for clip in clips.values():
        if clip["voice"] == LAB_VOICE and clip["errors"] == 0:
            by_sample.setdefault(clip["sample"], {})[clip["take"]] = clip
    known = library_keys()
    entries = []
    _clear(DEST)
    DEST.mkdir(parents=True, exist_ok=True)
    for sample in samples:
        takes = by_sample.get(sample.id, {})
        clip = takes.get(take) if take else takes.get("performed") or takes.get("plain")
        if clip is None:
            print(f"  {sample.id}: no word-perfect {take or 'take'}; left to the system voice")
            continue
        text = sample.library
        if sample.count is not None:
            text = text.format(count=COUNT_WORDS[sample.count])
        tone = Personality(sample.personality)
        key = clip_key(tone, text)
        if known.get(key) != (tone, text):
            print(f"  {sample.id}: no longer a library line; skipped")
            continue
        source = lab / clip["files"]["opus"]
        data = source.read_bytes()
        name = f"{key}.ogg"
        (DEST / name).write_bytes(data)
        digest = hashlib.sha256(data).hexdigest()
        entries.append((tone, text, name, digest, round(float(clip["seconds"]), 2)))
        print(f"  {sample.id}: {clip['take']} -> {name}")
    (DEST / INDEX_FILE).write_text(build_index(VOICE_NAME, STATUS, entries), encoding="utf-8")
    index = parse_index((DEST / INDEX_FILE).read_bytes())
    print(f"Installed {len(index.clips)} of {index.total} lines into {DEST.relative_to(REPO)}.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--lab", type=Path, default=REPO / "voice-lab", help="voice lab folder")
    parser.add_argument("--take", choices=("performed", "plain"), help="default: performed")
    parser.add_argument("--remove", action="store_true", help="remove the private recordings")
    args = parser.parse_args(argv)
    if args.remove:
        _clear(DEST)
        print(f"Removed the private recordings from {DEST.relative_to(REPO)}.")
        return 0
    if not (args.lab / "out" / "clips.json").is_file():
        print(f"No voice lab output in {args.lab}.", file=sys.stderr)
        return 1
    return install(args.lab, args.take)


if __name__ == "__main__":
    sys.exit(main())
