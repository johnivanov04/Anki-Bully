"""Run the test suite repeatedly, keeping every run's complete log.

    python tools/repeat_tests.py 10                         # this Python
    python tools/repeat_tests.py 10 --python /tmp/anki-26.9.4/bin/python --logs /tmp/runs
    python tools/repeat_tests.py 5 -- tests/test_voice_qt.py -k valid_clip

For intermittent failures: each run's full pytest output (with ``-rfEw``: the
failures, errors and warnings it summarised) goes to ``<logs>/run-<n>.log``, and
the summary names every failing test and how often it failed, so nothing is lost
to a truncated terminal. A run that crashes (a signal or a non-zero exit with no
test summary) is reported as such, never retried or hidden. Qt runs use the
offscreen platform unless ``QT_QPA_PLATFORM`` is already set.
"""

from __future__ import annotations

import argparse
import collections
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
_SUMMARY = re.compile(r"^=*\s*(\d+ (?:passed|failed|errors?)\b.*?) in [\d.]+s", re.MULTILINE)
_FAILED = re.compile(r"^(FAILED|ERROR) (\S+)", re.MULTILINE)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    parser.add_argument("runs", type=int)
    parser.add_argument("--python", default=sys.executable, help="interpreter to test with")
    parser.add_argument("--logs", type=Path, default=None, help="default: a new temp folder")
    parser.add_argument("pytest_args", nargs="*", help="after --: passed to pytest")
    args = parser.parse_args(argv)
    logs = args.logs or Path(tempfile.mkdtemp(prefix="anki-bully-runs-"))
    logs.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "QT_QPA_PLATFORM": os.environ.get("QT_QPA_PLATFORM", "offscreen")}
    failures: collections.Counter[str] = collections.Counter()
    bad_runs = 0
    for run in range(1, args.runs + 1):
        log = logs / f"run-{run}.log"
        command = [args.python, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rfEw"]
        started = time.monotonic()
        with log.open("w", encoding="utf-8") as output:
            result = subprocess.run(
                [*command, *args.pytest_args],
                cwd=REPO,
                env=env,
                stdout=output,
                stderr=subprocess.STDOUT,
                check=False,
            )
        text = log.read_text(encoding="utf-8", errors="replace")
        summary = _SUMMARY.findall(text)
        failed = [name for _kind, name in _FAILED.findall(text)]
        failures.update(failed)
        if result.returncode != 0:
            bad_runs += 1
        outcome = summary[-1] if summary else f"no test summary (exit {result.returncode})"
        print(f"run {run}: {outcome} in {time.monotonic() - started:.0f}s -> {log}", flush=True)
    print(f"\n{bad_runs} of {args.runs} runs failed. Logs: {logs}")
    for name, count in failures.most_common():
        print(f"  {count}x {name}")
    return 1 if bad_runs else 0


if __name__ == "__main__":
    sys.exit(main())
