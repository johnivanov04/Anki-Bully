"""Phase 6B.1: an outside-process phone client for the listener inside Anki (development only).

    python python_client.py <pairing URI>

Plays the phone's side of the interop script with the prototype's simulated
phone, in a separate process from Anki (as a real phone would be), so the
in-Anki listener can be checked on CI runners without an iPhone or Android
device: Windows above all. Needs Python 3.13+ (TLS-PSK in ``ssl``).

Checks, in order: a wrong pairing key is rejected; pairing; the device
handshake (version, suite); a distraction is acknowledged; a replayed event and
an event from another session are acknowledged (the desktop must ignore both:
the driver counts the signals); a reconnect keeps acknowledgements; the
connection limit closes surplus connections at once; revocation closes the live
connection; the revoked key and the used pairing code are rejected.
"""

from __future__ import annotations

import _ssl
import socket
import ssl
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "prototype"))

from companion_link import phone_sim, protocol, tls
from companion_link.pairing import b64url, parse_pairing_uri
from companion_link.phone_sim import SimulatedPhone
from companion_link.protocol import PHONE_MESSAGES
from companion_link.server import MAX_CONNECTIONS

RESULTS: list[bool] = []
PHONE_SUITE = "ECDHE-PSK-CHACHA20-POLY1305"


def phone_like_context(identity: str, key: bytes) -> ssl.SSLContext:
    """What the phones negotiate: TLS 1.2 ECDHE-PSK with ChaCha20.

    The property is set through ``_ssl``'s own descriptor: with aqt 25.7.5,
    ``pip_system_certs`` replaces ``ssl.SSLContext`` in every process of the
    environment, and the stdlib property setter then recurses (MOBILE.md §5.3).
    """
    ctx = tls.client_context(identity, key)
    _ssl._SSLContext.maximum_version.__set__(ctx, ssl.TLSVersion.TLSv1_2)
    ctx.set_ciphers(PHONE_SUITE)
    return ctx


phone_sim.tls = type(
    "PhoneTls",
    (),
    {"client_context": staticmethod(phone_like_context), "SERVER_NAME": tls.SERVER_NAME},
)


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append(ok)
    print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}", flush=True)


def wrong_key_uri(uri: str) -> str:
    ticket = parse_pairing_uri(uri)
    wrong = bytes(b ^ 0xFF for b in ticket.secret)
    return uri.replace(b64url(ticket.secret), b64url(wrong))


def main() -> None:
    uri = sys.argv[1]

    try:
        SimulatedPhone().pair(wrong_key_uri(uri), lambda code: None)
        check("wrong pairing key rejected", False, "paired")
    except (ssl.SSLError, OSError) as e:
        check("wrong pairing key rejected", True, type(e).__name__)

    phone = SimulatedPhone()
    started = time.monotonic()
    paired = phone.pair(uri, lambda code: None)
    check("paired", paired, f"{(time.monotonic() - started) * 1000:.0f} ms")
    if not paired:
        return

    started = time.monotonic()
    phone.connect()
    phone.wait_for("welcome")
    sock = phone._sock
    assert sock is not None
    check(
        "device handshake",
        sock.version() == "TLSv1.2" and (sock.cipher() or ("",))[0] == PHONE_SUITE,
        f"{sock.version()} {(sock.cipher() or ('?',))[0]} in "
        f"{(time.monotonic() - started) * 1000:.0f} ms",
    )
    study = phone.wait_for("study", timeout=10, state="studying")
    check("study session with a lease", study["lease"] > 0, f"lease {study['lease']} s")

    sent = time.monotonic()
    phone.pick_up()
    ack = phone.wait_for("ack")
    check(
        "distraction acknowledged",
        phone.unacked() == 0,
        f"seq {ack['seq']}, round trip {(time.monotonic() - sent) * 1000:.1f} ms",
    )

    # A replay of that frame (same seq), then a fresh event bound to another session.
    replay = protocol.encode(
        "distraction", PHONE_MESSAGES, seq=ack["seq"], age_ms=0, session=phone.session
    )
    phone._send(replay)
    check(
        "replayed event acknowledged (desktop must ignore it)",
        phone.wait_for("ack")["seq"] == ack["seq"],
    )
    with phone._lock:
        phone._seq += 1
        other = protocol.encode(
            "distraction", PHONE_MESSAGES, seq=phone._seq, age_ms=0, session="0" * 32
        )
    phone._send(other)
    check(
        "event from another session acknowledged (desktop must ignore it)",
        phone.wait_for("ack")["seq"] == phone._seq,
    )

    phone.drop_connection()
    phone.connect()
    welcome = phone.wait_for("welcome")
    check(
        "reconnect keeps acknowledgements",
        welcome["acked"] == phone._seq,
        f"acked {welcome['acked']} of {phone._seq}",
    )

    # The live device connection holds one slot; open more raw connections than are left.
    assert phone._address is not None
    extras = [socket.create_connection(phone._address, timeout=2) for _ in range(MAX_CONNECTIONS)]
    closed = 0
    for extra in extras:
        extra.settimeout(1.0)
        try:
            closed += extra.recv(1) == b""
        except TimeoutError:
            pass  # still open: waiting for a handshake
        except OSError:
            closed += 1  # reset
    for extra in extras:
        extra.close()
    check(
        "connection limit closes surplus connections",
        closed >= 1,
        f"{closed} of {len(extras)} closed at once (limit {MAX_CONNECTIONS})",
    )

    marker = time.monotonic()
    phone.report_status("unavailable", "paused_by_user")  # the driver revokes on this
    try:
        bye = phone.wait_for("bye", timeout=10)
        check(
            "revocation closes the live connection",
            True,
            f"bye {bye['reason']} {(time.monotonic() - marker) * 1000:.0f} ms after the marker",
        )
    except Exception as e:
        check("revocation closes the live connection", False, type(e).__name__)
    phone.close()

    try:
        phone.connect()
        phone.wait_for("welcome", timeout=3)
        check("revoked key rejected", False, "welcomed")
    except (ssl.SSLError, OSError, ConnectionError) as e:
        check("revoked key rejected", True, type(e).__name__)
    phone.close()

    try:
        ok = SimulatedPhone().pair(uri, lambda code: None)
        check("used pairing code rejected", not ok, "paired" if ok else "closed")
    except (ssl.SSLError, OSError) as e:
        check("used pairing code rejected", True, type(e).__name__)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        check("script completed", False, f"{type(e).__name__}: {e}")
    print(f"SUMMARY {sum(RESULTS)}/{len(RESULTS)} checks passed", flush=True)
    sys.exit(0 if RESULTS and all(RESULTS) else 1)
