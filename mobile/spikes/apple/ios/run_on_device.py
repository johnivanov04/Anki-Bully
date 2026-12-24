"""Launch the iOS link spike on a device and stream its log back (development only).

    python run_on_device.py <device id> <pairing URI> [variant] [--wait 240]

Used as the ``--client`` of mobile/spikes/interop_harness.py. Exits 0 when
the app reports that every check passed, 1 on failures, 2 on timeout. The
log is copied from the app's own container with ``devicectl``; nothing else
on the phone is read.
"""

import argparse
import subprocess
import sys
import tempfile
import time
from pathlib import Path

BUNDLE_ID = "dev.ankibully.spike.link"


def devicectl(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["xcrun", "devicectl", *args], capture_output=True, text=True, timeout=120
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("device")
    parser.add_argument("uri")
    parser.add_argument("variant", nargs="?", default="ecdhe-psk-chacha")
    parser.add_argument("--wait", type=float, default=240)
    args = parser.parse_args()

    launch = devicectl(
        "device",
        "process",
        "launch",
        "--device",
        args.device,
        "--terminate-existing",
        BUNDLE_ID,
        args.uri,
        args.variant,
    )
    if launch.returncode != 0:
        print("LAUNCH FAILED", launch.stderr.strip()[-600:], flush=True)
        sys.exit(3)
    print("launched", flush=True)
    printed = 0
    deadline = time.monotonic() + args.wait
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "interop.log"
        while time.monotonic() < deadline:
            time.sleep(3)
            copy = devicectl(
                "device",
                "copy",
                "from",
                "--device",
                args.device,
                "--domain-type",
                "appDataContainer",
                "--domain-identifier",
                BUNDLE_ID,
                "--source",
                "Documents/interop.log",
                "--destination",
                str(target),
            )
            if copy.returncode != 0 or not target.exists():
                continue
            lines = target.read_text().splitlines()
            for line in lines[printed:]:
                print(line, flush=True)
            printed = len(lines)
            if any(line.split()[1:2] == ["DONE"] for line in lines):  # "  4.907s DONE ..."
                sys.exit(0 if any("all checks passed" in line for line in lines) else 1)
    print("TIMEOUT waiting for the app", flush=True)
    sys.exit(2)


if __name__ == "__main__":
    main()
