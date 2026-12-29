"""Development check: the iPhone app's protocol code against the real desktop listener.

Runs the add-on's own ``CompanionLink`` (production code, this checkout) on
127.0.0.1 and drives it with ``companion-check``, a macOS build of the app's
``Shared/Core`` Swift sources. Synthetic events only: no Screen Time, no
phone, no Anki. Needs macOS (Network.framework), Xcode's swiftc and Python 3.13
(TLS-PSK):

    uv run -p 3.13 --no-project python mobile/ios/Tools/desktop_interop.py

Prints one line per check and exits non-zero if any fails.
"""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
IOS = ROOT / "mobile" / "ios"
sys.path.insert(0, str(ROOT))

from anki_bully.core.companion_hub import CompanionHub, Monitoring, PhoneSignal, SignalKind  # noqa: E402
from anki_bully.core.companion_pairing import CredentialStore, OfferBook  # noqa: E402
from anki_bully.integration.companion_link import CompanionLink, tls_available  # noqa: E402

results: list[tuple[bool, str]] = []


def check(ok: object, label: str) -> None:
    results.append((bool(ok), label))
    print(f"{'PASS' if ok else 'FAIL'} {label}", flush=True)


def build(out: Path) -> Path:
    binary = out / "companion-check"
    sources = sorted(str(p) for p in (IOS / "Shared" / "Core").glob("*.swift"))
    sources.append(str(IOS / "Tools" / "companion-check" / "main.swift"))
    subprocess.run(["xcrun", "swiftc", "-O", "-o", str(binary), *sources], check=True)
    return binary


class Desktop:
    def __init__(self) -> None:
        self.credentials = CredentialStore()
        self.offers = OfferBook(time.monotonic)
        self.hub = CompanionHub(time.monotonic, self.credentials)
        self.signals: list[PhoneSignal] = []
        self.codes: list[str] = []
        self.unpaired: list[str] = []
        self.answer = True
        self.lock = threading.Lock()
        self.link = CompanionLink(
            self.hub,
            self.credentials,
            self.offers,
            confirm=self._confirm,
            on_signals=self._signals,
            on_paired=lambda _c: None,
            on_unpaired=self.unpaired.append,
            on_change=lambda: None,
            logger=logging.getLogger("interop"),
            host="127.0.0.1",
            port=0,
        )
        self.link.start()

    def _confirm(self, code: str) -> bool:
        self.codes.append(code)
        return self.answer

    def _signals(self, signals: list[PhoneSignal]) -> None:
        with self.lock:
            self.signals.extend(signals)

    def usage_signals(self) -> list[int | None]:
        with self.lock:
            return [
                s.used_seconds for s in self.signals if s.kind is SignalKind.PHONE_USAGE_THRESHOLD
            ]

    def kinds(self) -> list[SignalKind]:
        with self.lock:
            return [s.kind for s in self.signals]


def run(binary: Path, *args: str) -> str:
    done = subprocess.run([str(binary), *args], capture_output=True, text=True, timeout=60)
    return done.stdout.strip()


def main() -> int:
    if sys.platform != "darwin":
        print("SKIP: needs macOS (Network.framework)")
        return 0
    if not tls_available():
        print("SKIP: needs Python 3.13+ with TLS-PSK")
        return 0
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        binary = build(work)
        phone = work / "phone"
        phone.mkdir()
        desk = Desktop()
        try:
            scenario(binary, phone, desk)
        finally:
            desk.link.stop()
    failed = [label for ok, label in results if not ok]
    print(f"{len(results) - len(failed)} passed, {len(failed)} failed")
    return 1 if failed else 0


def scenario(binary: Path, phone: Path, desk: Desktop) -> None:
    d = str(phone)

    # Pairing refused on the desktop ("Don't match").
    desk.answer = False
    offer = desk.link.begin_pairing()
    out = run(binary, "pair", offer.to_uri(), d)
    shown = out.splitlines()[0].removeprefix("code ") if out else ""
    check(desk.codes and desk.codes[-1] == shown, "both sides computed the same confirmation code")
    check(
        "error link closed" in out and "paired" not in out.splitlines()[-1:],
        "refused pairing fails on the phone",
    )
    check(len(desk.credentials) == 0, "refused pairing stores nothing on the desktop")

    # The consumed offer can't be used again. (Keep the listener open by reviewing: after
    # a refused pairing an idle desktop closes it, which refuses even the TCP connection.)
    out = run(binary, "pair", offer.to_uri(), d)
    check("error link refused" in out, "after a refused pairing an idle desktop stops listening")
    desk.link.set_study_state("studying")
    out = run(binary, "pair", offer.to_uri(), d)
    check("error link notAccepted" in out, "a used pairing code is rejected in the handshake")
    desk.link.set_study_state("idle")

    # Pairing with the typed code is the same secret; here the QR link, confirmed.
    desk.answer = True
    offer = desk.link.begin_pairing()
    out = run(binary, "pair", offer.to_uri(), d)
    check(out.endswith("paired"), "pairing confirmed on the desktop")
    check(len(desk.credentials) == 1, "the desktop holds exactly one credential")
    info = desk.link.last_connection
    check(
        info is not None
        and info.version == "TLSv1.2"
        and info.cipher == "ECDHE-PSK-CHACHA20-POLY1305",
        "TLS 1.2 ECDHE-PSK-CHACHA20-POLY1305 negotiated",
    )

    # Idle: the listener is closed (no offer, not reviewing).
    time.sleep(0.3)
    out = run(binary, "study", d)
    check("error link refused" in out, "while Anki isn't reviewing, nothing listens (refused)")

    # Reviewing.
    desk.link.set_study_state("studying")
    session_started = time.monotonic()
    out = run(binary, "study", d)
    check("studying" in out, "the phone reads 'studying' after hello")
    check("0xccac" in out, "the phone negotiated suite 0xCCAC")
    check(run(binary, "bind", d, "30") == "bound", "a schedule binds to the review session")
    check(run(binary, "status", d, "active") == "status sent", "status 'active' acknowledged")
    check(
        desk.hub.monitoring() is Monitoring.UNCONFIRMED,
        "desktop shows iPhone monitoring as unconfirmed",
    )

    out = run(binary, "threshold", d, "used10s")
    check("delivered" in out, "threshold 10 s delivered and acknowledged")
    check(desk.usage_signals() == [10], "the desktop got one usage signal for 10 s")

    out = run(binary, "threshold", d, "used10s")
    check("alreadyReported" in out, "the phone doesn't report the same threshold twice")

    # Force a resend (as if the phone had lost its record): the desktop drops it too.
    state_file = phone / "companion-state.json"
    state = json.loads(state_file.read_text())
    state["monitor"]["reported"] = []
    state_file.write_text(json.dumps(state))
    out = run(binary, "threshold", d, "used10s")
    check(
        "delivered" in out and desk.usage_signals() == [10],
        "a repeated threshold is acknowledged but ignored",
    )

    out = run(binary, "threshold", d, "used30s", "75")
    check("delivered" in out, "an event dated before the session is acknowledged")
    check(desk.usage_signals() == [10], "an event dated before the session is ignored")
    # A genuinely stale one: inside the session, but over 60 s old on arrival.
    time.sleep(max(0.0, 64 - (time.monotonic() - session_started)))
    state = json.loads(state_file.read_text())
    state["monitor"]["reported"] = [10]
    state_file.write_text(json.dumps(state))
    out = run(binary, "threshold", d, "used30s", "62")
    check("delivered" in out, "a stale event is acknowledged")
    check(
        SignalKind.STALE_EVENT in desk.kinds() and desk.usage_signals() == [10],
        "an event 62 s old is stale, not acted on",
    )

    out = run(binary, "threshold", d, "not-a-threshold")
    check("unknownThreshold" in out, "unknown event names are ignored")

    # Break: the listener closes; the threshold is dropped, not queued.
    desk.link.set_study_state("break")
    time.sleep(0.3)
    out = run(binary, "threshold", d, "used60s")
    check("desktopNotReviewing" in out, "during a break the threshold is dropped")
    desk.link.set_study_state("studying")  # same session resumes
    out = run(binary, "threshold", d, "used120s")
    check(
        "delivered" in out and desk.usage_signals() == [10, 120],
        "after the break the same session continues",
    )
    check(60 not in desk.usage_signals(), "the threshold from the break was never delivered later")

    # A new review session: the schedule's counts belong to the old one.
    desk.link.set_study_state("idle")
    desk.link.set_study_state("studying")
    out = run(binary, "threshold", d, "used180s")
    check("newDesktopSession" in out, "a new review session stops the old schedule")
    check(desk.usage_signals() == [10, 120], "nothing reached the new session")
    out = run(binary, "threshold", d, "used180s")
    check("noSchedule" in out, "after stopping, thresholds are ignored")

    # Wrong session forged by hand: bind to a made-up token.
    state = json.loads(state_file.read_text())
    state["monitor"] = {
        "id": "00000000-0000-0000-0000-000000000001",
        "desktopSession": "0" * 32,
        "started": state.get("lastReport", {}).get("at", 0),
        "ends": 9e9,
        "reported": [],
    }
    state_file.write_text(json.dumps(state))
    out = run(binary, "threshold", d, "used10s")
    check(
        "newDesktopSession" in out and desk.usage_signals() == [10, 120],
        "a wrong-session report never reaches the desktop",
    )

    # Revocation on the desktop: the old key fails the handshake.
    revoked = desk.link.revoke()
    check(revoked is not None, "desktop revoked the phone")
    out = run(binary, "study", d)
    check("error link notAccepted" in out, "a revoked key is rejected in the handshake")

    # Pair again, then unpair from the phone.
    offer = desk.link.begin_pairing()
    out = run(binary, "pair", offer.to_uri(), d)
    check(out.endswith("paired"), "pairing again works")
    out = run(binary, "unpair", d)
    check(out == "unpaired", "unpair acknowledged")
    check(len(desk.credentials) == 0 and len(desk.unpaired) == 1, "the desktop forgot the phone")

    # Wrong secret: a forged link with a random key.
    live = desk.link.begin_pairing()
    forged = f"ankibully://pair?v=1&k=AQIDBAUGBwgJCgsMDQ4PEBESExQ&h=127.0.0.1&p={live.port}"
    out = run(binary, "pair", forged, d)
    check("error link notAccepted" in out, "a wrong pairing secret is rejected")
    check(len(desk.credentials) == 0, "nothing paired after a forged attempt")


if __name__ == "__main__":
    sys.exit(main())
