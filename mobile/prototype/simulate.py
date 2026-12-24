"""Scripted demo of the companion link over real loopback TLS (synthetic events only).

    uv run -p 3.13 --no-project python mobile/prototype/simulate.py

Prints what each side sees: pairing with a confirmation code, the study
session lifecycle (the listener exists only while pairing or studying), one
intervention-worthy signal per episode, resends after a dropped connection,
screen off (dormant), revoked permission, a lost link, breaks, unpairing and
a revoked phone being refused.
"""

import queue
import ssl
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from companion_link.hub import CompanionHub, PhoneSignal, SignalKind
from companion_link.pairing import CredentialStore, OfferBook
from companion_link.phone_sim import SimulatedPhone
from companion_link.server import DesktopServer

START = time.monotonic()


def say(who: str, text: str) -> None:
    print(f"{time.monotonic() - START:6.2f}s  {who:<8} {text}")


def main() -> None:
    signals: queue.Queue[PhoneSignal] = queue.Queue()
    credentials = CredentialStore()
    hub = CompanionHub(time.monotonic, credentials, heartbeat_timeout=2.0, stale_after=5.0)

    def confirm(code: str) -> bool:
        say("desktop", f'asks: "Does your phone show {code}?" -> user clicks Yes')
        return True

    server = DesktopServer(hub, credentials, OfferBook(), confirm=confirm, on_signal=signals.put)
    server.start()
    say("desktop", f"companion on (TLS self-test passed); listening: {server.listening}")

    failures: list[str] = []

    def expect(kind: SignalKind, label: str) -> None:
        try:
            signal = signals.get(timeout=5)
        except queue.Empty:
            failures.append(label)
            say("desktop", f"MISSING {kind}  <- {label}")
            return
        extra = f" ({signal.reason})" if signal.reason else ""
        ok = signal.kind is kind
        if not ok:
            failures.append(label)
        say("desktop", f"{'signal' if ok else 'WRONG'} {signal.kind}{extra}  <- {label}")

    def quiet(label: str) -> None:
        time.sleep(0.3)  # demo pacing only; the tests use queues
        if not signals.empty():
            failures.append(label)
        say("desktop", f"no signal  <- {label}" if signals.empty() else "UNEXPECTED signal")

    offer = server.begin_pairing()
    uri = offer.to_uri()
    say("desktop", f"pairing: listener opened on 127.0.0.1:{offer.port}")
    say("desktop", "shows QR code: " + uri.split("k=")[0] + "k=<secret>&...")
    phone = SimulatedPhone()
    phone.pair(uri, lambda code: say("phone", f"shows {code}"))
    assert phone.credential is not None
    say("phone", "paired; device key stored (Keychain/Keystore in the real apps)")

    say("phone", f"pick_up() outside a session -> sent: {phone.pick_up()}")
    while server.listening:
        time.sleep(0.1)
    say("desktop", "pairing done: listener closed until a study session starts")

    server.set_study_state("studying")
    say("desktop", f"review started: listener reopened on the same port ({server.port})")
    phone.connect()
    study = phone.wait_for("study", state="studying")
    say("phone", f"desktop says 'studying' (lease {study['lease']} s) -> monitoring starts")
    phone.report_status("active")
    expect(SignalKind.MONITORING_ACTIVE, "phone reports monitoring active")

    phone.pick_up()
    expect(SignalKind.PHONE_DISTRACTION, "phone picked up")
    phone.pick_up()
    quiet("picked up again within the same episode")
    phone.put_down()
    expect(SignalKind.PHONE_CLEARED, "phone put down")

    phone.drop_connection()
    say("phone", "Wi-Fi drops; picks up the phone while offline (queued)")
    phone.pick_up()
    phone.connect()
    phone.wait_for("ack")
    expect(SignalKind.PHONE_DISTRACTION, "reconnected: the queued event is resent with its age")
    phone.put_down()
    expect(SignalKind.PHONE_CLEARED, "phone put down")
    phone.drop_connection()
    phone.connect()
    phone.report_status("active")
    phone.wait_for("ack")
    quiet("reconnected again: nothing is delivered twice")

    phone.pick_up()
    expect(SignalKind.PHONE_DISTRACTION, "phone picked up")
    phone.screen_off()
    expect(SignalKind.PHONE_CLEARED, "screen turned off: phone use has ended")
    expect(SignalKind.MONITORING_DORMANT, "dormant, not unavailable")
    phone.screen_on()
    expect(SignalKind.MONITORING_ACTIVE, "screen on again")

    phone.report_status("unavailable", "permission_revoked")
    expect(SignalKind.MONITORING_UNAVAILABLE, "user revoked usage access on the phone")
    phone.report_status("active")
    expect(SignalKind.MONITORING_ACTIVE, "access granted again")

    say("phone", "goes silent (app suspended), no heartbeats")
    expect(SignalKind.MONITORING_UNAVAILABLE, "heartbeat timeout (here 2 s; 45 s in the design)")
    phone.heartbeat()
    expect(SignalKind.MONITORING_ACTIVE, "phone heard again")

    server.set_study_state("break")
    phone.wait_for("study", state="break")
    bye = phone.wait_for("bye")
    say("desktop", f"break: goodbye ({bye['reason']}); listener open: {server.listening}")
    say("phone", f"break: pick_up() sent: {phone.pick_up()}")
    server.set_study_state("studying")
    phone.connect()
    phone.wait_for("study", state="studying")
    say("phone", "break over: reconnected, same session")

    phone.unpair()
    phone.wait_for("bye")
    say("phone", "unpaired from the phone; the desktop deleted its key")
    expect(SignalKind.MONITORING_UNAVAILABLE, "unpair")
    try:
        phone.connect()
        say("phone", "UNEXPECTED: reconnected after unpairing")
    except ssl.SSLError as e:
        say("phone", f"reconnect refused in the TLS handshake ({e.reason})")

    phone.close()
    server.stop()
    say("desktop", "companion off: listener closed")
    print("\nAll expectations met." if not failures else f"\nFAILED: {failures}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
