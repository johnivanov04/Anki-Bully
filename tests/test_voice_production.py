"""Natural-voice production tooling (Phase 5.2C): IDs, resume, checks, review and export.

Synthetic bytes stand in for audio: nothing here generates or plays sound.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from anki_bully.core.messages import Personality
from anki_bully.core.voice import clip_key, library_lines, parse_index
from tools.voices import production as prod

LINES = prod.library()
FIRST, SECOND = LINES[0], LINES[1]


def _audio(lab: Path, line: prod.Line, take: str, data: bytes = b"OggS tone", **over: Any) -> Any:
    path = lab / "takes" / f"{line.key}-{take}.ogg"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    audio = {
        "file": path.relative_to(lab).as_posix(),
        "sha256": hashlib.sha256(data).hexdigest(),
        "seconds": 2.5,
        "lufs": -18.1,
        "true_peak_dbtp": -2.0,
        "sample_peak": 0.7,
        "limited_db": 0.0,
        "watermark": {"wav": 1.0, "opus": 1.0},
    }
    return {**audio, **over}


def _record(
    manifest: Any, lab: Path, line: prod.Line, take: str = "plain", errors: int = 0, **over: Any
) -> None:
    job = prod.Job(line, take, prod.script_for(line, take, {}) or line.text, prod.seeds_for(0))
    prod.record_take(
        manifest,
        job,
        candidates=[{"seed": 0, "errors": errors, "transcript": line.text, "diff": []}],
        chosen_seed=0,
        audio=_audio(lab, line, take, **over),
        provenance={"model_revision": "test"},
    )


def _approve(manifest: Any, line: prod.Line, take: str = "plain") -> None:
    sha = manifest["lines"][line.key]["takes"][take]["audio"]["sha256"]
    applied, skipped = prod.apply_reviews(
        manifest, {line.key: {"take": take, "sha256": sha, "verdict": "approved"}}
    )
    assert (applied, skipped) == (1, [])


# -- Lines, IDs and scripts ------------------------------------------------------------------------


def test_lines_are_the_library_with_deterministic_keys() -> None:
    assert [(line.personality, line.text) for line in LINES] == [
        (tone.value, text) for tone, text in library_lines()
    ]
    assert all(line.key == clip_key(Personality(line.personality), line.text) for line in LINES)
    assert prod.library() == LINES, "same order and keys every time"
    assert len({line.key for line in LINES}) == len(LINES) == 228


def test_the_committed_expressive_scripts_keep_every_word() -> None:
    scripts = prod.load_expressive()
    assert len(scripts) >= 10
    by_key = {line.key: line for line in LINES}
    for key, script in scripts.items():
        assert prod.spoken_words(script) == prod.spoken_words(by_key[key].text)
        assert script != by_key[key].text, "an expressive take adds delivery"


@pytest.mark.parametrize(
    ("script", "problem"),
    [
        ("Still with me? [chuckle] Your next card is ready.", "exactly"),  # dropped words
        ("Still with me, friend? Your next card is ready when you are.", "exactly"),
    ],
)
def test_an_expressive_script_that_changes_words_is_refused(
    tmp_path: Path, script: str, problem: str
) -> None:
    line = next(line for line in LINES if line.text.startswith("Still with me?"))
    path = tmp_path / "expressive.json"
    path.write_text(json.dumps({line.key: script}), encoding="utf-8")
    with pytest.raises(prod.ProductionError, match=problem):
        prod.load_expressive(path)
    path.write_text(json.dumps({"0" * 20: line.text}), encoding="utf-8")
    with pytest.raises(prod.ProductionError, match="current library line"):
        prod.load_expressive(path)


def test_spoken_words_ignore_tags_and_read_counts_as_words() -> None:
    assert prod.spoken_words("[sigh] 3 this session... That's it!") == [
        "three",
        "this",
        "session",
        "that's",
        "it",
    ]


# -- Resume and re-record -------------------------------------------------------------------------


def test_generation_resumes_where_it_stopped(tmp_path: Path) -> None:
    lines = LINES[:3]
    expressive = {FIRST.key: f"[chuckle] {FIRST.text}"}
    manifest = prod.new_manifest()
    jobs = prod.pending(manifest, lines, expressive)
    assert [(j.line.key, j.take) for j in jobs] == [
        (FIRST.key, "plain"),
        (FIRST.key, "expressive"),
        (SECOND.key, "plain"),
        (LINES[2].key, "plain"),
    ]
    _record(manifest, tmp_path, FIRST)
    path = tmp_path / "manifest.json"
    prod.save_manifest(manifest, path)
    reloaded = prod.load_manifest(path)  # a new run after an interruption
    assert [(j.line.key, j.take) for j in prod.pending(reloaded, lines, expressive)] == [
        (FIRST.key, "expressive"),
        (SECOND.key, "plain"),
        (LINES[2].key, "plain"),
    ]
    # An unfinished take (no processed audio) is redone.
    reloaded["lines"][FIRST.key]["takes"]["plain"]["audio"] = {}
    assert (FIRST.key, "plain") in {(j.line.key, j.take) for j in prod.pending(reloaded, lines, {})}


def test_a_changed_script_is_recorded_again(tmp_path: Path) -> None:
    manifest = prod.new_manifest()
    job = prod.Job(FIRST, "expressive", f"[sigh] {FIRST.text}", prod.seeds_for(0))
    prod.record_take(
        manifest,
        job,
        candidates=[{"seed": 0, "errors": 0}],
        chosen_seed=0,
        audio=_audio(tmp_path, FIRST, "expressive"),
        provenance={},
    )
    assert not prod.pending(manifest, [FIRST], {FIRST.key: job.script}, ["expressive"])
    changed = {FIRST.key: f"[chuckle] {FIRST.text}"}
    assert [j.script for j in prod.pending(manifest, [FIRST], changed, ["expressive"])] == [
        changed[FIRST.key]
    ]


def test_rerecording_one_line_uses_new_seeds_and_drops_its_review(tmp_path: Path) -> None:
    manifest = prod.new_manifest()
    _record(manifest, tmp_path, FIRST)
    _record(manifest, tmp_path, SECOND)
    _approve(manifest, FIRST)
    before = [j.seeds for j in prod.pending(prod.new_manifest(), [FIRST], {})]
    assert prod.rerecord(manifest, [FIRST.key], LINES) == [FIRST.key]
    jobs = prod.pending(manifest, LINES[:2], {})
    assert [(j.line.key, j.take) for j in jobs] == [(FIRST.key, "plain")], "only that line"
    assert set(jobs[0].seeds).isdisjoint(before[0]), "not the same audio again"
    assert "review" not in manifest["lines"][FIRST.key]
    with pytest.raises(prod.ProductionError):
        prod.rerecord(manifest, ["f" * 20], LINES)


def test_the_manifest_is_written_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "manifest.json"
    manifest = prod.new_manifest()
    _record(manifest, tmp_path, FIRST)
    prod.save_manifest(manifest, path)
    before = path.read_bytes()

    def interrupted(*_args: object, **_kwargs: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(json, "dump", interrupted)
    with pytest.raises(KeyboardInterrupt):
        prod.save_manifest(prod.new_manifest(), path)
    assert path.read_bytes() == before
    assert not [p.name for p in tmp_path.iterdir() if p.name.startswith(".manifest-")]


# -- Checks ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"errors": 1}, "transcript"),
        ({"lufs": -23.0}, "loudness"),
        ({"true_peak_dbtp": -0.5}, "true peak"),
        ({"sample_peak": 1.0}, "clipped"),
        ({"watermark": {"wav": 1.0, "opus": 0.0}}, "watermark missing"),
        ({"watermark": {"wav": 1.0}}, "watermark not checked"),
        ({"sha256": None}, "checksum"),
    ],
)
def test_quality_problems_block_approval(tmp_path: Path, change: Any, problem: str) -> None:
    manifest = prod.new_manifest()
    errors = change.pop("errors", 0)
    _record(manifest, tmp_path, FIRST, errors=errors, **change)
    take = manifest["lines"][FIRST.key]["takes"]["plain"]
    assert any(problem in p for p in prod.quality_problems(take))
    applied, skipped = prod.apply_reviews(
        manifest,
        {FIRST.key: {"take": "plain", "sha256": take["audio"]["sha256"], "verdict": "approved"}},
    )
    assert applied == 0
    assert "can't be approved" in skipped[0]


def test_a_clean_take_has_no_problems(tmp_path: Path) -> None:
    manifest = prod.new_manifest()
    _record(manifest, tmp_path, FIRST)
    assert prod.quality_problems(manifest["lines"][FIRST.key]["takes"]["plain"]) == []


# -- Review ----------------------------------------------------------------------------------------


def test_a_review_applies_only_to_the_audio_that_was_heard(tmp_path: Path) -> None:
    manifest = prod.new_manifest()
    _record(manifest, tmp_path, FIRST)
    heard = manifest["lines"][FIRST.key]["takes"]["plain"]["audio"]["sha256"]
    _record(manifest, tmp_path, FIRST, data=b"OggS a new take")  # re-recorded meanwhile
    applied, skipped = prod.apply_reviews(
        manifest, {FIRST.key: {"take": "plain", "sha256": heard, "verdict": "approved"}}
    )
    assert applied == 0
    assert "re-recorded" in skipped[0]
    assert prod.approved_takes(manifest, LINES) == []


def test_rejections_and_notes_are_recorded(tmp_path: Path) -> None:
    manifest = prod.new_manifest()
    _record(manifest, tmp_path, FIRST)
    sha = manifest["lines"][FIRST.key]["takes"]["plain"]["audio"]["sha256"]
    applied, _ = prod.apply_reviews(
        manifest,
        {FIRST.key: {"take": "plain", "sha256": sha, "verdict": "rejected", "note": "rushed"}},
        reviewer="me",
    )
    assert applied == 1
    review = manifest["lines"][FIRST.key]["review"]
    assert (review["verdict"], review["note"], review["reviewer"]) == ("rejected", "rushed", "me")
    assert prod.approved_takes(manifest, LINES) == []


def test_a_new_take_replaces_its_review(tmp_path: Path) -> None:
    manifest = prod.new_manifest()
    _record(manifest, tmp_path, FIRST)
    _approve(manifest, FIRST)
    _record(manifest, tmp_path, FIRST, data=b"OggS different")
    assert "review" not in manifest["lines"][FIRST.key]


# -- Export and verification -----------------------------------------------------------------------


def test_export_writes_only_approved_clean_takes(tmp_path: Path) -> None:
    lab, dest = tmp_path / "lab", tmp_path / "anki_bully" / "voices" / "natural"
    manifest = prod.new_manifest()
    _record(manifest, lab, FIRST)
    _record(manifest, lab, SECOND)
    _approve(manifest, FIRST)
    dest.mkdir(parents=True)
    (dest / "notes.txt").write_text("mine")
    assert prod.export(manifest, LINES, lab, dest) == 1
    index = parse_index((dest / "index.json").read_bytes())
    assert index.status == "private-prototype"
    assert list(index.clips) == [FIRST.key]
    assert index.ignored == 0
    clip = dest / f"{FIRST.key}.ogg"
    assert hashlib.sha256(clip.read_bytes()).hexdigest() == index.clips[FIRST.key].sha256
    assert (dest / "notes.txt").read_text() == "mine", "only its own files are replaced"
    with pytest.raises(prod.ProductionError, match="every line"):
        prod.export(manifest, LINES, lab, dest, status="approved")


def test_export_refuses_a_take_that_changed_on_disk(tmp_path: Path) -> None:
    manifest = prod.new_manifest()
    _record(manifest, tmp_path, FIRST)
    _approve(manifest, FIRST)
    (tmp_path / manifest["lines"][FIRST.key]["takes"]["plain"]["audio"]["file"]).write_bytes(b"x")
    with pytest.raises(prod.ProductionError, match="checksum"):
        prod.export(manifest, LINES, tmp_path, tmp_path / "out")
    assert not (tmp_path / "out" / "index.json").exists()


def test_stale_lines_are_reported_and_never_exported(tmp_path: Path) -> None:
    manifest = prod.new_manifest()
    old = prod.Line(clip_key(Personality.FRIENDLY, "An older wording."), "friendly", "x")
    _record(manifest, tmp_path, old)
    _approve(manifest, old)
    assert prod.stale_keys(manifest, LINES) == [old.key]
    assert prod.export(manifest, LINES, tmp_path, tmp_path / "out") == 0
    assert f"stale: {old.key}" in prod.verify(manifest, LINES, tmp_path, {})


def test_verify_finds_changed_files_and_older_scripts(tmp_path: Path) -> None:
    manifest = prod.new_manifest()
    _record(manifest, tmp_path, FIRST)
    assert prod.verify(manifest, LINES, tmp_path, {}) == []
    manifest["lines"][FIRST.key]["takes"]["plain"]["script_sha"] = "0" * 16
    (tmp_path / manifest["lines"][FIRST.key]["takes"]["plain"]["audio"]["file"]).unlink()
    problems = prod.verify(manifest, LINES, tmp_path, {})
    assert any("older script" in p for p in problems)
    assert any("missing" in p for p in problems)


# -- The listening page ----------------------------------------------------------------------------


def test_the_listening_page_lists_takes_and_problems(tmp_path: Path) -> None:
    manifest = prod.new_manifest(voice="Test </script> voice")
    _record(manifest, tmp_path, FIRST)
    _record(manifest, tmp_path, SECOND, lufs=-25.0)
    page = prod.build_page(manifest, LINES, tmp_path, tmp_path / "review.html")
    text = page.read_text(encoding="utf-8")
    assert text.count("</script>") == 1, "data can't close the script element"
    assert "Test &lt;/script&gt; voice" in text
    data = prod.page_data(manifest, LINES, tmp_path, tmp_path)
    first = next(row for row in data if row["key"] == FIRST.key)
    assert first["takes"][0]["src"] == f"takes/{FIRST.key}-plain.ogg"
    assert first["takes"][0]["problems"] == []
    second = next(row for row in data if row["key"] == SECOND.key)
    assert any("loudness" in p for p in second["takes"][0]["problems"])
    assert len(data) == len(LINES), "unrecorded lines are listed too"


def test_jobs_round_trip_for_the_generator(tmp_path: Path) -> None:
    """The generator runs on Python 3.11 without the add-on: it gets its jobs as JSON,
    and a resumed run skips what is already recorded."""
    jobs = prod.pending(prod.new_manifest(), LINES[:2], {FIRST.key: f"[sigh] {FIRST.text}"})
    again = prod.jobs_from_json(prod.jobs_to_json(jobs))
    assert again == jobs
    manifest = prod.new_manifest()
    _record(manifest, tmp_path, FIRST)
    assert [prod.is_done(manifest, job) for job in again] == [True, False, False]


def test_the_module_imports_without_the_add_on() -> None:
    """Nothing from anki_bully at import time (the voice lab's environment is 3.11)."""
    import ast

    tree = ast.parse(Path(prod.__file__).read_text(encoding="utf-8"))
    top_level = [
        node
        for node in tree.body
        if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("anki_bully")
    ]
    assert top_level == []


def test_the_command_line(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    lab = tmp_path / "lab"
    args = ["--manifest", str(tmp_path / "m.json"), "--lab", str(lab)]
    assert prod.main([*args, "status"]) == 0
    assert "228 lines" in capsys.readouterr().out
    jobs_file = tmp_path / "jobs.json"
    assert (
        prod.main(
            [*args, "plan", "--personality", "strict", "--limit", "3", "--json", str(jobs_file)]
        )
        == 0
    )
    planned = prod.jobs_from_json(jobs_file.read_text(encoding="utf-8"))
    assert len(planned) == 3
    assert {job.line.personality for job in planned} == {"strict"}
    assert prod.main([*args, "rerecord", FIRST.key]) == 0
    assert prod.load_manifest(tmp_path / "m.json")["lines"][FIRST.key]["attempt"] == 1
    assert prod.main([*args, "page"]) == 0
    assert (lab / "review.html").is_file()
    assert prod.main([*args, "verify"]) == 0
    dest = tmp_path / "voice"
    assert prod.main([*args, "export", "--dest", str(dest)]) == 0
    assert parse_index((dest / "index.json").read_bytes()).clips == {}
    assert prod.main([*args, "export", "--dest", str(dest), "--status", "approved"]) == 1
