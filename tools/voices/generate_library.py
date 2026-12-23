"""Record natural-voice takes offline, resumably, into the voice lab (never the add-on).

Runs in the voice lab's own environment (pinned Chatterbox Turbo, Whisper and the
Perth watermarker; see ``voice-lab/README.md``), never in Anki's or the
project's:

    python tools/voices/production.py plan --json voice-lab/production/jobs.json [--limit 2]
    voice-lab/.venv/bin/python tools/voices/generate_library.py voice-lab/production/jobs.json

The plan comes from the project's environment, which reads the message library
(``plan`` accepts ``--only KEY ...``, ``--personality`` and ``--limit``). For each
job not yet recorded (:func:`production.is_done`), it generates one
candidate per seed, transcribes each with Whisper and keeps the one closest to
the script, then trims, loudness-normalises and peak-limits it (the voice lab's
``postprocess`` code), encodes Ogg Opus, checks that no sample clips and that
the Perth watermark survives in both the master and the Opus file, and records
the take with its checksum and provenance. The manifest is saved after every
take, so an interrupted run resumes where it stopped; ``production.py
rerecord KEY`` re-records a line with new seeds.

**Not run by the project's tests** (it needs the model). Generating the whole
library is a deliberate step for after redistribution permission is settled;
outputs stay in ``voice-lab/production/``, which Git ignores, and reach the
add-on only through ``production.py export`` after human review.
"""

from __future__ import annotations

import argparse
import hashlib
import platform
import subprocess
import sys
import time
from importlib import metadata
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import production as prod  # noqa: E402

SETTINGS = {"temperature": 0.8, "top_p": 0.95, "top_k": 1000, "repetition_penalty": 1.2}
"""The voice lab's generation settings (the ones the approved prototype used)."""


def _lab_modules(lab: Path) -> Any:
    sys.path.insert(0, str(lab))
    import asr
    import lab as lab_setup
    import postprocess
    import voices

    return lab_setup, asr, postprocess, voices


def _git_commit() -> str:
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=prod.REPO, capture_output=True, text=True, check=False
        )
    except OSError:
        return "unknown"
    return result.stdout.strip() or "unknown"


def _versions() -> dict[str, str]:
    found = {"python": platform.python_version()}
    for name in ("chatterbox-tts", "torch", "transformers", "resemble-perth", "soundfile"):
        try:
            found[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            found[name] = "missing"
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("jobs", type=Path, help="from `production.py plan --json`")
    parser.add_argument("--lab", type=Path, default=prod.REPO / "voice-lab")
    parser.add_argument("--out", type=Path, default=prod.PRODUCTION)
    parser.add_argument("--device", default="mps", help="mps or cpu")
    args = parser.parse_args(argv)

    lab_setup, asr, postprocess, voices = _lab_modules(args.lab.resolve())
    import librosa
    import numpy as np
    import perth
    import pyloudnorm
    import soundfile as sf
    import torch
    from scipy.signal import resample_poly

    manifest_path = args.out / "manifest.json"
    manifest = prod.load_manifest(manifest_path)
    planned = prod.jobs_from_json(args.jobs.read_text(encoding="utf-8"))
    jobs = [job for job in planned if not prod.is_done(manifest, job)]
    print(f"{len(jobs)} take(s) to record.", flush=True)
    if not jobs:
        return 0

    model = lab_setup.load_model(args.device)  # refuses to run without the watermarker
    voices.use_voice(model, voices.BY_ID["turbo"])
    checker = asr.Checker()
    detector = perth.PerthImplicitWatermarker()
    provenance_base = {
        "model": lab_setup.MODEL_REPO,
        "model_revision": lab_setup.MODEL_REVISION,
        "voice": "turbo built-in conditionals (conds.pt)",
        "whisper": asr.WHISPER,
        "whisper_revision": asr.WHISPER_REVISION,
        "settings": SETTINGS,
        "device": args.device,
        "versions": _versions(),
        "tool_commit": _git_commit(),
        "targets": {
            "lufs": postprocess.TARGET_LUFS,
            "true_peak_dbtp": postprocess.PEAK_CEILING_DBTP,
            "max_limiting_db": postprocess.MAX_LIMITING_DB,
            "opus_level": postprocess.OPUS_LEVEL,
        },
    }
    if postprocess.TARGET_LUFS != prod.TARGET_LUFS or (
        postprocess.PEAK_CEILING_DBTP != prod.PEAK_CEILING_DBTP
    ):
        raise SystemExit("voice-lab/postprocess.py targets differ from production.py's checks")

    started = time.perf_counter()
    for number, job in enumerate(jobs, 1):
        candidates, waves = [], {}
        for seed in job.seeds:
            torch.manual_seed(seed)
            t0 = time.perf_counter()
            wav = model.generate(job.script, **SETTINGS).squeeze(0).numpy()
            transcript = checker.transcribe(wav, model.sr)
            errors, words, diff = asr.word_errors(job.line.text, transcript)
            candidates.append(
                {
                    "seed": seed,
                    "errors": errors,
                    "words": words,
                    "diff": diff,
                    "transcript": transcript,
                    "raw_seconds": round(len(wav) / model.sr, 2),
                    "gen_seconds": round(time.perf_counter() - t0, 2),
                }
            )
            waves[seed] = wav
        best = min(candidates, key=lambda c: c["errors"])
        raw = waves[best["seed"]]

        sr = model.sr
        audio = postprocess.trim(raw, sr)
        meter = pyloudnorm.Meter(sr)
        gain_db = postprocess.TARGET_LUFS - meter.integrated_loudness(audio)
        source = audio
        limited_db = 0.0
        for _ in range(3):  # limiting lowers loudness slightly: re-aim (as the lab does)
            peak_after = postprocess.true_peak_db(source) + gain_db
            excess = peak_after - postprocess.PEAK_CEILING_DBTP - postprocess.MAX_LIMITING_DB
            if excess > 0:
                gain_db -= excess
            scaled = (source * 10 ** (gain_db / 20)).astype("float32")
            audio, limited_db = postprocess.limit(scaled, sr, postprocess.PEAK_CEILING_DBTP)
            shortfall = postprocess.TARGET_LUFS - meter.integrated_loudness(audio)
            if abs(shortfall) < 0.2 or limited_db >= postprocess.MAX_LIMITING_DB - 0.1:
                break
            gain_db += shortfall

        name = f"{job.line.key}-{job.take}"
        master = args.out / "wav" / f"{name}.wav"
        opus = args.out / "opus" / f"{name}.ogg"
        for path in (master, opus):
            path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(master, audio, sr, subtype="PCM_16")
        sf.write(
            opus,
            resample_poly(audio, 2, 1).astype("float32"),
            48000,
            format="OGG",
            subtype="OPUS",
            compression_level=postprocess.OPUS_LEVEL,
        )
        marks = {}
        for fmt, path in (("wav", master), ("opus", opus)):
            decoded, dsr = librosa.load(path, sr=None)
            marks[fmt] = float(detector.get_watermark(decoded, sample_rate=dsr))
        decoded_opus, _ = librosa.load(opus, sr=None)
        data = opus.read_bytes()
        prod.record_take(
            manifest,
            job,
            candidates=candidates,
            chosen_seed=best["seed"],
            audio={
                "file": opus.relative_to(args.out).as_posix(),
                "master": master.relative_to(args.out).as_posix(),
                "sha256": hashlib.sha256(data).hexdigest(),
                "bytes": len(data),
                "seconds": round(len(audio) / sr, 2),
                "lufs": round(float(meter.integrated_loudness(audio)), 1),
                "true_peak_dbtp": round(postprocess.true_peak_db(audio), 1),
                "sample_peak": round(float(np.max(np.abs(decoded_opus))), 4),
                "limited_db": round(limited_db, 1),
                "watermark": marks,
            },
            provenance={**provenance_base, "script": job.script, "seeds": list(job.seeds)},
        )
        prod.save_manifest(manifest, manifest_path)
        take = manifest["lines"][job.line.key]["takes"][job.take]
        problems = prod.quality_problems(take)
        print(
            f"[{number}/{len(jobs)}] {job.line.key} {job.take:10s} seed {best['seed']} "
            f"errors {[c['errors'] for c in candidates]} {take['audio']['seconds']:.1f}s"
            + (f"  ⚠ {'; '.join(problems)}" if problems else ""),
            flush=True,
        )
    print(f"Done in {time.perf_counter() - started:.0f}s. Next: production.py page", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
