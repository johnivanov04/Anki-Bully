"""Run the Android spike's interop script on an emulator or device (development only).

    python run_on_emulator.py <adb serial> <pairing URI> [--host-alias 10.0.2.2]

Used as the ``--client`` of mobile/spikes/interop_harness.py. An emulator
reaches the host computer at 10.0.2.2, so the URI's ``h=`` is rewritten
(pass ``--host-alias ''`` for a phone on the same Wi-Fi). The log is read
from the app's own files with ``run-as`` (debug builds only).
"""

import argparse
import os
import re
import shlex
import subprocess
import sys
import time

PACKAGE = "dev.ankibully.spike"


def adb(serial: str, *args: str) -> subprocess.CompletedProcess[str]:
    tool = os.environ.get("ADB", "adb")
    return subprocess.run([tool, "-s", serial, *args], capture_output=True, text=True, timeout=60)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("serial")
    parser.add_argument("uri")
    parser.add_argument("--host-alias", default="10.0.2.2")
    parser.add_argument("--wait", type=float, default=180)
    args = parser.parse_args()
    uri = args.uri
    if args.host_alias:
        uri = re.sub(r"&h=[^&]+", f"&h={args.host_alias}", uri)
    adb(args.serial, "shell", "am", "force-stop", PACKAGE)
    start = adb(
        args.serial, "shell", f"am start -n {PACKAGE}/.MainActivity --es interop {shlex.quote(uri)}"
    )
    if start.returncode != 0 or "Error" in start.stdout:
        print("START FAILED", start.stdout, start.stderr, flush=True)
        sys.exit(3)
    printed = 0
    deadline = time.monotonic() + args.wait
    while time.monotonic() < deadline:
        time.sleep(1)
        lines = adb(args.serial, "shell", "run-as", PACKAGE, "cat", "files/interop.log").stdout
        rows = [r.split(" ", 2)[-1] for r in lines.splitlines() if r.strip()]
        for row in rows[printed:]:
            print(row, flush=True)
        printed = len(rows)
        if any(r.startswith("DONE") for r in rows):
            sys.exit(0 if any("all checks passed" in r for r in rows) else 1)
    print("TIMEOUT", flush=True)
    sys.exit(2)


if __name__ == "__main__":
    main()
