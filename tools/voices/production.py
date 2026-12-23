"""Natural-voice library production: what to record, checks, human review and export.

Pure Python (no AI, no audio libraries), so it's tested with the add-on. The
generator (``tools/voices/generate_library.py``) runs in the voice lab's separate
environment and keeps all of its state through this module.

    python tools/voices/production.py status
    python tools/voices/production.py plan [--takes ...] [--only KEY ...] [--json FILE]
    python tools/voices/production.py rerecord KEY [KEY ...]
    python tools/voices/production.py page                 # the listening page
    python tools/voices/production.py apply-reviews FILE   # exported from the page
    python tools/voices/production.py export [--status private-prototype]
    python tools/voices/production.py verify

**Lines and IDs.** Every line of the library (:func:`anki_bully.core.voice.library_lines`)
is identified by its recording key, :func:`~anki_bully.core.voice.clip_key`: a hash of
the personality and the exact text. The key is deterministic, survives reordering,
and changes when the text changes, so an edited line is simply a new line.

**Takes.** ``plain`` is the line exactly as shown on screen. ``expressive`` adds
delivery cues (punctuation, and Chatterbox Turbo's tags such as ``[sigh]``) from
``tools/voices/expressive.json``, keyed by the line's key; a script that adds,
drops or changes a word is refused. Lines without one get only the plain take.

**Two environments.** This module needs only the standard library when it's
imported, so the generator can use it from the voice lab's Python 3.11
environment; the commands that read the message library (``plan``, ``export``,
...) run in the project's environment (Python 3.12+). ``plan --json`` hands the
generator its list of jobs.

**State** is ``voice-lab/production/manifest.json`` (ignored by Git, like every
recording), written atomically after each take, so an interrupted run resumes
where it stopped: :func:`pending` lists the takes still missing or whose script
changed. :func:`rerecord` discards a line's takes and review; its next attempt
uses new seeds. Each take records its provenance (model and revision, library
versions, device, seeds, settings, script, transcript, processing targets,
time) and its audio metrics and checksum.

**Checks** (:func:`quality_problems`): the transcript matches the script word for
word, loudness is on target, the true peak is under the ceiling, no sample
clips, and the Perth watermark is detected in the distributed file. A take with
problems can't be approved.

**Review.** :func:`build_page` writes a listening page; the reviewer approves one
take per line or rejects them, and exports the decisions. :func:`apply_reviews`
records a decision only for the exact audio that was heard (its SHA-256), so a
re-recorded take needs a new review.

**Export** (:func:`export`) copies approved, clean takes of current lines into a
voice folder with an ``index.json``. The status is ``private-prototype`` unless
``approved`` is requested, which also requires every library line to be
approved. Even then, ``tools/package_addon.py`` packages the voice only if it is
listed in ``APPROVED_VOICES``, which stays empty until redistribution permission
is on file (docs/VOICE.md). Nothing here sends anything anywhere.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import sys
import tempfile
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

# The add-on's message library is imported where it's used (it needs Python 3.12+).

INDEX_FILE = "index.json"
MANIFEST_FORMAT = 1
TAKES = ("plain", "expressive")
PRODUCTION = REPO / "voice-lab" / "production"
MANIFEST = PRODUCTION / "manifest.json"
EXPRESSIVE = Path(__file__).with_name("expressive.json")
VOICE_FOLDER = REPO / "anki_bully" / "voices" / "natural"
VOICE_NAME = "Chatterbox Turbo built-in voice (AI-generated)"
SEEDS_PER_ATTEMPT = 3

TARGET_LUFS = -18.0
LUFS_TOLERANCE = 1.0
PEAK_CEILING_DBTP = -1.5
CLIPPING_SAMPLE_PEAK = 0.999
WATERMARK_MIN = 1.0
"""Perth's detector returns 1.0 for watermarked audio and 0.0 without one."""
DISTRIBUTED_FORMAT = "opus"
STATUSES = ("private-prototype", "approved")
VERDICTS = ("approved", "rejected")

_TAG = re.compile(r"\[[a-z ]+\]")
_NUMBERS = {
    "2": "two",
    "3": "three",
    "4": "four",
    "5": "five",
    "6": "six",
    "7": "seven",
    "8": "eight",
    "9": "nine",
}


class ProductionError(Exception):
    pass


@dataclass(frozen=True)
class Line:
    key: str
    personality: str
    """``friendly``, ``strict`` or ``ruthless``."""
    text: str


@dataclass(frozen=True)
class Job:
    line: Line
    take: str
    script: str
    seeds: range


def library() -> list[Line]:
    """Every line to record, in the library's stable order."""
    from anki_bully.core.voice import clip_key, library_lines

    return [Line(clip_key(tone, text), tone.value, text) for tone, text in library_lines()]


def spoken_words(text: str) -> list[str]:
    """The words a script says (tags and punctuation removed, digits as words)."""
    lowered = _TAG.sub(" ", text.lower()).replace("\u2019", "'")
    return [_NUMBERS.get(w, w) for w in re.findall(r"[a-z0-9']+", lowered)]


def script_hash(script: str) -> str:
    return hashlib.sha256(script.encode()).hexdigest()[:16]


def load_expressive(path: Path = EXPRESSIVE, lines: Sequence[Line] | None = None) -> dict[str, str]:
    """Expressive scripts by key. Raises if one changes the words or isn't a current line."""
    if not path.is_file():
        return {}
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ProductionError(f"{path.name}: expected an object of key -> script")
    by_key = {line.key: line for line in (lines if lines is not None else library())}
    scripts: dict[str, str] = {}
    for key, value in raw.items():
        script = value.get("script") if isinstance(value, dict) else value
        line = by_key.get(key)
        if line is None:
            raise ProductionError(f"{path.name}: {key} isn't a current library line")
        if not isinstance(script, str) or spoken_words(script) != spoken_words(line.text):
            raise ProductionError(f"{path.name}: {key} doesn't say exactly the line's words")
        scripts[key] = script
    return scripts


def script_for(line: Line, take: str, expressive: Mapping[str, str]) -> str | None:
    if take == "plain":
        return line.text
    return expressive.get(line.key)


# -- The manifest -------------------------------------------------------------------------------


def new_manifest(voice: str = VOICE_NAME) -> dict[str, Any]:
    return {"format": MANIFEST_FORMAT, "voice": voice, "lines": {}}


def load_manifest(path: Path = MANIFEST) -> dict[str, Any]:
    if not path.exists():
        return new_manifest()
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("format") != MANIFEST_FORMAT:
        raise ProductionError(f"{path}: not a production manifest this tool understands")
    return manifest


def save_manifest(manifest: Mapping[str, Any], path: Path = MANIFEST) -> None:
    """Write atomically: an interrupted run leaves the previous manifest intact."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=".manifest-", suffix=".json")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(manifest, file, indent=1, ensure_ascii=False)
            file.write("\n")
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _entry(manifest: dict[str, Any], line: Line) -> dict[str, Any]:
    entry: dict[str, Any] = manifest["lines"].setdefault(
        line.key,
        {"personality": line.personality, "text": line.text, "attempt": 0, "takes": {}},
    )
    return entry


def seeds_for(attempt: int, count: int = SEEDS_PER_ATTEMPT) -> range:
    """Seeds of an attempt: a re-recording never repeats an earlier attempt's audio."""
    return range(attempt * count, attempt * count + count)


def pending(
    manifest: Mapping[str, Any],
    lines: Iterable[Line],
    expressive: Mapping[str, str],
    takes: Sequence[str] = TAKES,
) -> list[Job]:
    """Takes still to generate: missing, unfinished, or recorded from another script."""
    jobs = []
    for line in lines:
        entry = manifest["lines"].get(line.key, {})
        attempt = int(entry.get("attempt", 0))
        for take in takes:
            script = script_for(line, take, expressive)
            if script is None:
                continue
            job = Job(line, take, script, seeds_for(attempt))
            if not is_done(manifest, job):
                jobs.append(job)
    return jobs


def jobs_to_json(jobs: Sequence[Job]) -> str:
    """The generator's input (it can't read the message library itself)."""
    rows = [
        {
            "key": j.line.key,
            "personality": j.line.personality,
            "text": j.line.text,
            "take": j.take,
            "script": j.script,
            "seeds": [j.seeds.start, j.seeds.stop],
        }
        for j in jobs
    ]
    return json.dumps({"format": MANIFEST_FORMAT, "jobs": rows}, indent=1, ensure_ascii=False)


def jobs_from_json(text: str) -> list[Job]:
    raw = json.loads(text)
    if not isinstance(raw, dict) or raw.get("format") != MANIFEST_FORMAT:
        raise ProductionError("not a jobs file from `production.py plan --json`")
    return [
        Job(
            Line(row["key"], row["personality"], row["text"]),
            row["take"],
            row["script"],
            range(*row["seeds"]),
        )
        for row in raw["jobs"]
    ]


def is_done(manifest: Mapping[str, Any], job: Job) -> bool:
    """Already recorded from this script (a resumed run skips it)."""
    take = manifest["lines"].get(job.line.key, {}).get("takes", {}).get(job.take)
    return bool(take and take.get("script_sha") == script_hash(job.script) and take.get("audio"))


def record_take(
    manifest: dict[str, Any],
    job: Job,
    *,
    candidates: Sequence[Mapping[str, Any]],
    chosen_seed: int,
    audio: Mapping[str, Any],
    provenance: Mapping[str, Any],
) -> None:
    """Store a finished take (replacing an earlier one and any review of it)."""
    entry = _entry(manifest, job.line)
    entry["takes"][job.take] = {
        "script": job.script,
        "script_sha": script_hash(job.script),
        "chosen_seed": chosen_seed,
        "candidates": [dict(c) for c in candidates],
        "audio": dict(audio),
        "provenance": {**provenance, "recorded_at": _now()},
    }
    review = entry.get("review")
    if review and review.get("take") == job.take:
        entry.pop("review")


def rerecord(manifest: dict[str, Any], keys: Iterable[str], lines: Sequence[Line]) -> list[str]:
    """Discard these lines' takes and review; their next attempt uses new seeds."""
    by_key = {line.key: line for line in lines}
    done = []
    for key in keys:
        line = by_key.get(key)
        if line is None:
            raise ProductionError(f"{key} isn't a current library line")
        entry = _entry(manifest, line)
        entry["attempt"] = int(entry.get("attempt", 0)) + 1
        entry["takes"] = {}
        entry.pop("review", None)
        done.append(key)
    return done


def stale_keys(manifest: Mapping[str, Any], lines: Iterable[Line]) -> list[str]:
    """Recorded lines that are no longer in the library (edited or removed text)."""
    current = {line.key for line in lines}
    return sorted(k for k in manifest["lines"] if k not in current)


# -- Checks ---------------------------------------------------------------------------------------


def quality_problems(take: Mapping[str, Any]) -> list[str]:
    """Why a take can't be approved (empty if it can)."""
    audio = take.get("audio") or {}
    if not audio:
        return ["not processed"]
    problems = []
    chosen = next(
        (c for c in take.get("candidates", []) if c.get("seed") == take.get("chosen_seed")), None
    )
    if chosen is None:
        problems.append("no transcript check")
    elif chosen.get("errors") != 0:
        problems.append(f"transcript differs from the script ({chosen.get('diff')})")
    lufs = audio.get("lufs")
    if not isinstance(lufs, int | float) or abs(lufs - TARGET_LUFS) > LUFS_TOLERANCE:
        problems.append(f"loudness {lufs} LUFS, not {TARGET_LUFS:g} ± {LUFS_TOLERANCE:g}")
    peak = audio.get("true_peak_dbtp")
    if not isinstance(peak, int | float) or peak > PEAK_CEILING_DBTP:
        problems.append(f"true peak {peak} dBTP above {PEAK_CEILING_DBTP:g}")
    sample_peak = audio.get("sample_peak")
    if not isinstance(sample_peak, int | float) or sample_peak >= CLIPPING_SAMPLE_PEAK:
        problems.append("clipped samples")
    marks = audio.get("watermark") or {}
    if not isinstance(marks.get(DISTRIBUTED_FORMAT), int | float):
        problems.append("watermark not checked")
    elif any(not isinstance(v, int | float) or v < WATERMARK_MIN for v in marks.values()):
        problems.append("watermark missing")
    digest = audio.get("sha256")
    if not (isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)):
        problems.append("no checksum")
    return problems


def _verified_file(root: Path, audio: Mapping[str, Any]) -> Path:
    path = root / str(audio.get("file", ""))
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()) or path.is_symlink() or not path.is_file():
        raise ProductionError(f"{audio.get('file')!r} is missing or outside the lab")
    if hashlib.sha256(path.read_bytes()).hexdigest() != audio.get("sha256"):
        raise ProductionError(f"{audio.get('file')!r} doesn't match its checksum")
    return path


# -- Review -------------------------------------------------------------------------------------


def apply_reviews(
    manifest: dict[str, Any], reviews: Mapping[str, Any], reviewer: str = ""
) -> tuple[int, list[str]]:
    """Record the page's decisions. Returns ``(applied, skipped reasons)``.

    A decision is ``{"take": ..., "sha256": ..., "verdict": "approved"|"rejected",
    "note": ...}`` by key. It applies only if that take still has exactly that audio,
    and an approval only if the take passes :func:`quality_problems`.
    """
    applied, skipped = 0, []
    for key, decision in reviews.items():
        entry = manifest["lines"].get(key)
        if entry is None or not isinstance(decision, dict):
            skipped.append(f"{key}: unknown line")
            continue
        verdict = decision.get("verdict")
        take = entry["takes"].get(str(decision.get("take")))
        if verdict not in VERDICTS or take is None:
            skipped.append(f"{key}: no such take or verdict")
            continue
        if take["audio"].get("sha256") != decision.get("sha256"):
            skipped.append(f"{key}: re-recorded since it was heard")
            continue
        if verdict == "approved" and (problems := quality_problems(take)):
            skipped.append(f"{key}: can't be approved ({'; '.join(problems)})")
            continue
        entry["review"] = {
            "take": decision["take"],
            "sha256": decision["sha256"],
            "verdict": verdict,
            "note": str(decision.get("note", ""))[:500],
            "reviewer": reviewer,
            "reviewed_at": _now(),
        }
        applied += 1
    return applied, skipped


def approved_takes(manifest: Mapping[str, Any], lines: Iterable[Line]) -> list[tuple[Line, str]]:
    """``(line, take)`` for every current line whose approved take is still clean."""
    found = []
    for line in lines:
        entry = manifest["lines"].get(line.key)
        review = (entry or {}).get("review")
        if not review or review.get("verdict") != "approved":
            continue
        take = entry["takes"].get(review["take"]) if entry else None
        if take is None or take["audio"].get("sha256") != review.get("sha256"):
            continue
        if take.get("script_sha") != script_hash(take.get("script", "")):
            continue
        if not quality_problems(take):
            found.append((line, review["take"]))
    return found


# -- Export -------------------------------------------------------------------------------------


def export(
    manifest: Mapping[str, Any],
    lines: Sequence[Line],
    lab: Path,
    dest: Path,
    *,
    status: str = "private-prototype",
) -> int:
    """Write approved takes and an ``index.json`` into ``dest``. Returns the clip count.

    Replaces only what a previous export made (the index and ``<key>.ogg`` files).
    ``approved`` requires every library line to be approved.
    """
    from anki_bully.core.messages import Personality
    from anki_bully.core.voice import build_index, parse_index

    if status not in STATUSES:
        raise ProductionError(f"status must be one of {STATUSES}")
    chosen: list[tuple[Line, str]] = approved_takes(manifest, lines)
    if status == "approved" and len(chosen) != len(lines):
        raise ProductionError(
            f"only {len(chosen)} of {len(lines)} lines are approved; "
            "an approved voice needs every line"
        )
    sources = []
    for line, take in chosen:
        audio = manifest["lines"][line.key]["takes"][take]["audio"]
        sources.append((line, _verified_file(lab, audio), audio))
    if dest.is_symlink():
        raise ProductionError(f"{dest} is a symlink")
    dest.mkdir(parents=True, exist_ok=True)
    for old in dest.iterdir():
        if old.name == INDEX_FILE or re.fullmatch(r"[0-9a-f]{20}\.ogg", old.name):
            old.unlink()
    entries = []
    for line, source, audio in sources:
        name = f"{line.key}.ogg"
        (dest / name).write_bytes(source.read_bytes())
        entries.append(
            (Personality(line.personality), line.text, name, audio["sha256"], audio["seconds"])
        )
    text = build_index(str(manifest.get("voice", VOICE_NAME)), status, entries)
    index = parse_index(text.encode())
    if index.ignored or len(index.clips) != len(entries):
        raise ProductionError("the exported index doesn't match the library")
    (dest / INDEX_FILE).write_text(text, encoding="utf-8")
    return len(entries)


def verify(
    manifest: Mapping[str, Any], lines: Sequence[Line], lab: Path, expressive: Mapping[str, str]
) -> list[str]:
    """Problems with the recorded library (empty when every take checks out)."""
    problems = [f"stale: {key}" for key in stale_keys(manifest, lines)]
    for line in lines:
        entry = manifest["lines"].get(line.key)
        for take_name, take in (entry or {}).get("takes", {}).items():
            script = script_for(line, take_name, expressive)
            if script is not None and take.get("script_sha") != script_hash(script):
                problems.append(f"{line.key} {take_name}: recorded from an older script")
            if take.get("audio"):
                try:
                    _verified_file(lab, take["audio"])
                except ProductionError as exc:
                    problems.append(f"{line.key} {take_name}: {exc}")
    return problems


# -- The listening page -------------------------------------------------------------------------


def page_data(manifest: Mapping[str, Any], lines: Sequence[Line], page_dir: Path, lab: Path) -> Any:
    rows = []
    for line in lines:
        entry = manifest["lines"].get(line.key) or {}
        takes = []
        for name, take in entry.get("takes", {}).items():
            audio = take.get("audio") or {}
            if not audio:
                continue
            src = os.path.relpath(lab / str(audio.get("file", "")), page_dir)
            chosen: dict[str, Any] = next(
                (c for c in take["candidates"] if c.get("seed") == take.get("chosen_seed")), {}
            )
            takes.append(
                {
                    "take": name,
                    "script": take.get("script", ""),
                    "src": Path(src).as_posix(),
                    "sha256": audio.get("sha256"),
                    "seconds": audio.get("seconds"),
                    "transcript": chosen.get("transcript", ""),
                    "problems": quality_problems(take),
                }
            )
        review = entry.get("review") or {}
        rows.append(
            {
                "key": line.key,
                "personality": line.personality,
                "text": line.text,
                "takes": takes,
                "review": {k: review.get(k) for k in ("take", "sha256", "verdict", "note")},
            }
        )
    return rows


def build_page(manifest: Mapping[str, Any], lines: Sequence[Line], lab: Path, out: Path) -> Path:
    """A self-contained listening page; decisions are kept in the browser until exported."""
    data = json.dumps(page_data(manifest, lines, out.parent, lab), ensure_ascii=False)
    data = data.replace("</", "<\\/")  # never closes the script element
    title = html.escape(str(manifest.get("voice", VOICE_NAME)))
    out.parent.mkdir(parents=True, exist_ok=True)
    template = REVIEW_PAGE.read_text(encoding="utf-8")
    out.write_text(template.replace("{{title}}", title).replace("{{data}}", data), encoding="utf-8")
    return out


REVIEW_PAGE = Path(__file__).with_name("review_page.html")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# -- Command line -------------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("--manifest", type=Path, default=MANIFEST)
    parser.add_argument("--lab", type=Path, default=PRODUCTION, help="where takes are stored")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    plan = commands.add_parser("plan")
    plan.add_argument("--takes", default=",".join(TAKES))
    plan.add_argument("--only", nargs="*", default=None, help="line keys")
    plan.add_argument("--personality", choices=("friendly", "strict", "ruthless"))
    plan.add_argument("--limit", type=int, default=None, help="at most this many takes")
    plan.add_argument("--json", type=Path, help="write the jobs for generate_library.py")
    again = commands.add_parser("rerecord")
    again.add_argument("keys", nargs="+")
    commands.add_parser("page")
    reviews = commands.add_parser("apply-reviews")
    reviews.add_argument("file", type=Path)
    reviews.add_argument("--reviewer", default="")
    out = commands.add_parser("export")
    out.add_argument("--dest", type=Path, default=VOICE_FOLDER)
    out.add_argument("--status", choices=STATUSES, default="private-prototype")
    commands.add_parser("verify")
    args = parser.parse_args(argv)

    lines = library()
    try:
        expressive = load_expressive(lines=lines)
        manifest = load_manifest(args.manifest)
        if args.command == "status":
            jobs = pending(manifest, lines, expressive)
            approved = approved_takes(manifest, lines)
            print(
                f"{len(lines)} lines ({len(expressive)} with an expressive script); "
                f"{len(jobs)} takes to record; {len(approved)} lines approved; "
                f"{len(stale_keys(manifest, lines))} stale."
            )
        elif args.command == "plan":
            chosen = [
                line
                for line in lines
                if (args.only is None or line.key in args.only)
                and (args.personality is None or line.personality == args.personality)
            ]
            jobs = pending(manifest, chosen, expressive, args.takes.split(","))[: args.limit]
            if args.json is not None:
                args.json.parent.mkdir(parents=True, exist_ok=True)
                args.json.write_text(jobs_to_json(jobs), encoding="utf-8")
                print(f"Wrote {len(jobs)} job(s) to {args.json}.")
                return 0
            for job in jobs:
                print(f"{job.line.key} {job.take:10s} {job.line.personality:8s} {job.script}")
        elif args.command == "rerecord":
            done = rerecord(manifest, args.keys, lines)
            save_manifest(manifest, args.manifest)
            print(f"Marked {len(done)} line(s) for re-recording with new seeds.")
        elif args.command == "page":
            page = build_page(manifest, lines, args.lab, args.lab / "review.html")
            print(f"Open {page}")
        elif args.command == "apply-reviews":
            decisions = json.loads(args.file.read_text(encoding="utf-8"))
            applied, skipped = apply_reviews(manifest, decisions, args.reviewer)
            save_manifest(manifest, args.manifest)
            print(f"Applied {applied} decision(s).")
            for reason in skipped:
                print(f"  skipped {reason}")
        elif args.command == "export":
            count = export(manifest, lines, args.lab, args.dest, status=args.status)
            print(f"Exported {count} of {len(lines)} lines to {args.dest} ({args.status}).")
        else:
            problems = verify(manifest, lines, args.lab, expressive)
            for problem in problems:
                print(problem)
            print("OK" if not problems else f"{len(problems)} problem(s)")
            return 1 if problems else 0
    except ProductionError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
