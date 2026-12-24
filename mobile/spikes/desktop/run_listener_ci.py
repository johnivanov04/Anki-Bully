"""Phase 6B.1: the in-Anki listener check with an outside Python client, on any OS.

    python run_listener_ci.py <site-packages with aqt> <output folder>

The portable form of run_listener_in_anki.sh, for CI runners (Windows included):
starts run_listener_in_anki.py in an isolated, headless Anki (the isolation
guard creates <output folder>/base), runs python_client.py in a separate
process against the pairing URI it writes, signals the driver to continue, and
exits non-zero unless every listener and client check passed. Logs go to
<output folder>/anki.log and client.log.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    site, out = sys.argv[1], Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    base = out / "base"
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    with open(out / "anki.log", "w", encoding="utf-8") as anki_log:
        anki = subprocess.Popen(
            [sys.executable, str(HERE / "run_listener_in_anki.py"), site, str(base)],
            stdout=anki_log,
            stderr=subprocess.STDOUT,
            env=env,
        )
        offer = base / "offer.txt"
        deadline = time.monotonic() + 180
        while not (offer.exists() and offer.stat().st_size) and time.monotonic() < deadline:
            if anki.poll() is not None:
                break
            time.sleep(0.5)
        client_ok = False
        if offer.exists() and offer.stat().st_size:
            with open(out / "client.log", "w", encoding="utf-8") as client_log:
                client = subprocess.run(
                    [sys.executable, str(HERE / "python_client.py"), offer.read_text().strip()],
                    stdout=client_log,
                    stderr=subprocess.STDOUT,
                    timeout=180,
                )
            client_ok = client.returncode == 0
        else:
            print("no pairing offer from Anki", flush=True)
        if base.is_dir():
            (base / "client.done").touch()
        try:
            anki.wait(timeout=180)
        except subprocess.TimeoutExpired:
            anki.kill()
            print("Anki didn't exit", flush=True)

    log = (out / "anki.log").read_text(encoding="utf-8", errors="replace")
    for line in log.splitlines():
        if "[listener]" in line:
            print(line, flush=True)
    if (out / "client.log").exists():
        print((out / "client.log").read_text(encoding="utf-8", errors="replace"), flush=True)
    summary = re.search(r"\[listener\] (\d+) passed, (\d+) failed", log)
    listener_ok = summary is not None and summary.group(2) == "0" and int(summary.group(1)) > 0
    return 0 if listener_ok and client_ok else 1


if __name__ == "__main__":
    sys.exit(main())
