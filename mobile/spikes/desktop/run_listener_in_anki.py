"""Phase 6B: the prototype listener inside a real, isolated Anki (development only).

    QT_QPA_PLATFORM=offscreen <python with aqt> run_listener_in_anki.py <site-packages> <base>

Starts Anki through tools/headless/isolation.py (a throwaway base folder, a
private instance key: it can't reach your Anki or your data). The add-on is
not installed: this checks the companion listener itself inside Anki's
process, with Anki's patched ``ssl`` active. Once the profile is open it:

1. records how ``ssl`` is patched;
2. starts the prototype DesktopServer on the LAN address and writes a pairing
   URI to ``<base>/offer.txt`` for an outside client (the Swift CLI or a
   phone), playing the desktop's part of the interop script (study after the
   confirmation, revoke on the client's "done" marker);
3. waits for ``<base>/client.done``, then checks the listener's lifecycle
   (break, study, stop), a port already in use, an IPv6 loopback connection
   from the in-process simulated phone, and how late Qt's timers ran while
   all of this happened (the UI thread must never block).

Nothing is written outside <base>.
"""

from __future__ import annotations

import json
import socket
import ssl
import sys
import threading
import time
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "mobile" / "prototype"))

import aqt  # noqa: E402

from tools.headless.isolation import anki_argv, isolate_or_exit  # noqa: E402

KEY, BASE = isolate_or_exit(aqt, Path(sys.argv[2]))

from aqt import gui_hooks  # noqa: E402
from aqt.profiles import ProfileManager  # noqa: E402
from aqt.qt import QTimer  # noqa: E402
from companion_link.hub import CompanionHub, PhoneSignal  # noqa: E402
from companion_link.pairing import CredentialStore, OfferBook  # noqa: E402
from companion_link.phone_sim import SimulatedPhone  # noqa: E402
from companion_link.server import ConnectionInfo, DesktopServer, ListenerError  # noqa: E402

ProfileManager.setDefaultLang = lambda self, idx: self.setLang("en_US")  # type: ignore[method-assign]

PORT = 47830
RESULTS: list[tuple[str, bool, str]] = []
EVENTS: list[dict[str, Any]] = []
_lock = threading.Lock()


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, ok, detail))
    print(f"[listener] {'PASS' if ok else 'FAIL'} {name} {detail}", flush=True)


def lan_address() -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # no packet is sent
        address: str = s.getsockname()[0]
        return address


class Lag:
    """Measures how late a 50 ms Qt timer fires on the UI thread."""

    def __init__(self) -> None:
        self.worst = 0.0
        self.last = time.monotonic()
        self.timer = QTimer()
        self.timer.timeout.connect(self.tick)
        self.timer.start(50)

    def tick(self) -> None:
        now = time.monotonic()
        self.worst = max(self.worst, now - self.last - 0.05)
        self.last = now


def main() -> None:
    lag = Lag()
    patched = f"{ssl.SSLContext.__module__}.{ssl.SSLContext.__qualname__}"
    check("Anki has replaced ssl.SSLContext", ssl.SSLContext.__module__ != "ssl", patched)

    host = lan_address()
    credentials = CredentialStore()
    hub = CompanionHub(time.monotonic, credentials)
    state = {"studying": False, "revoked": False}
    server: DesktopServer

    def on_signal(signal: PhoneSignal) -> None:
        with _lock:
            EVENTS.append({"t": time.time(), "signal": signal.kind.value, "reason": signal.reason})
        if signal.reason == "paused_by_user" and not state["revoked"]:
            state["revoked"] = True
            threading.Thread(target=lambda: server.revoke(credentials.ids()[0])).start()

    def on_connection(info: ConnectionInfo) -> None:
        with _lock:
            EVENTS.append(
                {
                    "t": time.time(),
                    "handshake": info.kind,
                    "version": info.version,
                    "cipher": info.cipher,
                    "ipv6": info.peer_is_ipv6,
                }
            )

    def confirm(code: str) -> bool:
        if not state["studying"]:
            state["studying"] = True
            threading.Timer(0.5, server.set_study_state, args=("studying",)).start()
        return True

    server = DesktopServer(
        hub,
        credentials,
        OfferBook(),
        confirm=confirm,
        on_signal=on_signal,
        on_connection=on_connection,
        host=host,
        port=PORT,
    )
    server.start()
    check("listener closed until pairing or study", not server.listening)
    offer = server.begin_pairing()
    (BASE / "offer.txt").write_text(offer.to_uri())
    print(f"[listener] offer written; listening on {host}:{offer.port}", flush=True)

    def after_client() -> None:
        if not (BASE / "client.done").exists():
            QTimer.singleShot(500, after_client)
            return
        with _lock:
            handshakes = [e for e in EVENTS if "handshake" in e]
            signals = [
                e["signal"] + (f":{e['reason']}" if e["reason"] else "")
                for e in EVENTS
                if "signal" in e
            ]
        try:
            check(
                "outside client paired and connected inside Anki",
                any(h["handshake"] == "device" for h in handshakes),
                json.dumps(handshakes[:2]),
            )
            check(
                "one distraction signal (replayed and wrong-session events ignored)",
                signals.count("phone_distraction") == 1,
                json.dumps(signals),
            )
            server.set_study_state("break")
            check("break closes the listener", not server.listening)
            server.set_study_state("studying")
            check("study reopens it on the same port", server.listening and server.port == PORT)

            second = DesktopServer(
                CompanionHub(time.monotonic, CredentialStore()),
                CredentialStore(),
                OfferBook(),
                confirm=lambda c: True,
                on_signal=lambda s: None,
                host=host,
                port=PORT,
            )
            try:
                second.begin_pairing()
                check("a port in use is reported", False, "second listener opened")
            except ListenerError as e:
                check("a port in use is reported, not raised into Anki", True, str(e))

            server.stop()
            try:
                # 10 s: Windows retries a refused connect for about 2 s before reporting it.
                socket.create_connection((host, PORT), timeout=10).close()
                check("stop closes the port", False)
            except OSError as e:
                check(
                    "stop closes the port", isinstance(e, ConnectionRefusedError), type(e).__name__
                )

            # IPv6 loopback with the in-process simulated phone (Anki's patched ssl).
            creds6 = CredentialStore()
            v6 = DesktopServer(
                CompanionHub(time.monotonic, creds6),
                creds6,
                OfferBook(),
                confirm=lambda c: True,
                on_signal=lambda s: None,
                on_connection=on_connection,
                host="::1",
                port=0,
            )
            v6.start()
            phone = SimulatedPhone()
            try:
                ok = phone.pair(
                    v6.begin_pairing().to_uri().replace("h=::1", "h=%3A%3A1"), lambda c: None
                )
                with _lock:
                    last = [e for e in EVENTS if "handshake" in e][-1]
                check("IPv6 loopback pairing inside Anki", ok and last["ipv6"], json.dumps(last))
            except Exception as e:
                check("IPv6 loopback pairing inside Anki", False, f"{type(e).__name__}: {e}")
            phone.close()
            v6.stop()
            lag.timer.stop()
            check(
                "Qt timers never ran more than 250 ms late",
                lag.worst < 0.25,
                f"worst {lag.worst * 1000:.0f} ms",
            )
        except Exception as e:  # an exception here would otherwise vanish into Anki's handler
            check("listener steps ran without an exception", False, f"{type(e).__name__}: {e}")
        failed = [n for n, ok, _ in RESULTS if not ok]
        print(f"[listener] {len(RESULTS) - len(failed)} passed, {len(failed)} failed", flush=True)
        aqt.mw.unloadProfileAndExit()

    QTimer.singleShot(500, after_client)


gui_hooks.profile_did_open.append(lambda: QTimer.singleShot(300, main))
sys.argv = anki_argv(BASE)
aqt.run()
