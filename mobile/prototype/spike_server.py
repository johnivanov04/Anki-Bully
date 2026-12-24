"""Desktop side of the Phase 6B device spikes (development only, never shipped).

Runs the prototype's DesktopServer on a local-network address so real phone
clients (the Kotlin and Swift spikes) can pair and connect. Everything it
sees is written as JSON lines with wall-clock timestamps, so latencies can be
compared with timestamps taken by the scripts driving the phones on the same
computer.

    uv run -p 3.13 --no-project python mobile/prototype/spike_server.py \\
        --host 192.168.1.20 --port 47800 --offer-file offer.txt --auto-confirm

Commands on stdin, one per line: ``pair``, ``study``, ``break``, ``idle``,
``revoke``, ``status``, ``quit``. ``--impersonate`` instead runs a fake
desktop that knows no keys (every handshake must fail): the man-in-the-middle
check.

Nothing here touches Anki or its data. No QR library is needed: the URI and
the typed code are printed; ``--qr`` renders a terminal QR code only when
Nayuki's ``qrcodegen`` (MIT) is importable, e.g. ``--with qrcodegen``.
"""

import argparse
import json
import secrets
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))

from companion_link import tls
from companion_link.hub import CompanionHub, PhoneSignal
from companion_link.pairing import CredentialStore, DeviceCredential, OfferBook, b64url, unb64url
from companion_link.server import ConnectionInfo, DesktopServer

_print_lock = threading.Lock()


def log(event: str, **fields: Any) -> None:
    line = json.dumps({"t": round(time.time(), 4), "event": event, **fields})
    with _print_lock:
        print(line, flush=True)


def lan_address() -> str:
    """The address the default route uses (a UDP connect sends no packets)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.connect(("192.0.2.1", 9))  # TEST-NET-1: never routed anywhere real
        address: str = s.getsockname()[0]
        return address


def print_qr(text: str) -> None:
    try:
        from qrcodegen import QrCode  # type: ignore[import-not-found]
    except ImportError:
        log("qr_unavailable", hint="run with --with qrcodegen")
        return
    qr = QrCode.encode_text(text, QrCode.Ecc.MEDIUM)
    border = 2
    rows = []
    for y in range(-border, qr.get_size() + border, 2):
        row = ""
        for x in range(-border, qr.get_size() + border):
            top, bottom = qr.get_module(x, y), qr.get_module(x, y + 1)
            row += {(True, True): " ", (True, False): "▄", (False, True): "▀"}.get(
                (not top, not bottom), "█"
            )
        rows.append(row)
    with _print_lock:
        print("\n".join(rows), flush=True)


def impersonate(host: str, port: int) -> None:
    """A fake desktop that answers every identity with a key it made up."""
    context = tls.server_context(lambda identity: secrets.token_bytes(32))
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.create_server((host, port), family=family) as listener:
        log("impersonating", host=host, port=listener.getsockname()[1])
        while True:
            raw, address = listener.accept()
            raw.settimeout(tls.HANDSHAKE_TIMEOUT_SECONDS)
            try:
                with context.wrap_socket(raw, server_side=True) as s:
                    log("impersonation_SUCCEEDED", version=s.version(), peer=address[0])
            except (OSError, ValueError) as e:
                log("impersonation_failed", error=type(e).__name__, detail=str(e)[:80])


class PersistentCredentials(CredentialStore):
    """The spike's stand-in for the add-on's per-profile credential file (6B.1 restart test)."""

    def __init__(self, path: Path | None) -> None:
        super().__init__()
        self._path = path
        if path is not None and path.exists():
            for item in json.loads(path.read_text()):
                super().add(DeviceCredential(item["device"], unb64url(item["key"])))

    def _save(self) -> None:
        if self._path is None:
            return
        items = [{"device": i, "key": b64url(c.key)} for i in self.ids() if (c := self.get(i))]
        temporary = self._path.with_suffix(".tmp")
        temporary.touch(mode=0o600)
        temporary.write_text(json.dumps(items))
        temporary.replace(self._path)

    def add(self, credential: DeviceCredential) -> None:
        super().add(credential)
        self._save()

    def replace(self, credential: DeviceCredential) -> list[str]:
        replaced = super().replace(credential)
        self._save()
        return replaced

    def revoke(self, device_id: str) -> bool:
        revoked = super().revoke(device_id)
        self._save()
        return revoked


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default=None, help="default: the LAN address")
    parser.add_argument("--port", type=int, default=47800)
    parser.add_argument("--offer-file", type=Path, help="write each pairing URI here")
    parser.add_argument("--auto-confirm", action="store_true", help="accept every code")
    parser.add_argument("--qr", action="store_true")
    parser.add_argument("--impersonate", action="store_true")
    parser.add_argument("--heartbeat-timeout", type=float, default=45.0)
    parser.add_argument(
        "--credentials-file", type=Path,
        help="development only: keep paired phones across restarts (owner-only file)",
    )  # fmt: skip
    args = parser.parse_args()
    host = args.host or lan_address()

    if args.impersonate:
        impersonate(host, args.port)
        return

    credentials = PersistentCredentials(args.credentials_file)
    hub = CompanionHub(time.monotonic, credentials, heartbeat_timeout=args.heartbeat_timeout)

    def confirm(code: str) -> bool:
        log("confirm", code=code, accepted=args.auto_confirm)
        return bool(args.auto_confirm)

    def on_signal(signal: PhoneSignal) -> None:
        log("signal", kind=signal.kind.value, reason=signal.reason,
            used_s=signal.used_seconds,
            event_age_s=round(time.monotonic() - signal.at, 3))  # fmt: skip

    def on_connection(info: ConnectionInfo) -> None:
        log("handshake", kind=info.kind, version=info.version, cipher=info.cipher,
            ipv6=info.peer_is_ipv6)  # fmt: skip

    server = DesktopServer(
        hub, credentials, OfferBook(), confirm=confirm, on_signal=on_signal,
        on_connection=on_connection, host=host, port=args.port,
    )  # fmt: skip
    server.start()
    log("ready", host=host, port=args.port, listening=server.listening)

    for line in sys.stdin:
        command = line.strip()
        if command == "pair":
            offer = server.begin_pairing()
            uri = offer.to_uri()
            if args.offer_file:
                args.offer_file.write_text(uri)
            log("offer", uri=uri, manual_code=offer.manual_code(), port=offer.port)
            if args.qr:
                print_qr(uri)
        elif command in ("study", "break", "idle"):
            server.set_study_state("studying" if command == "study" else command)
            log("study_state", state=hub.study_state, listening=server.listening)
        elif command == "revoke":
            for device_id in credentials.ids():
                server.revoke(device_id)
            log("revoked", remaining=len(credentials))
        elif command == "status":
            log("status", monitoring=hub.monitoring().value, listening=server.listening,
                paired=len(credentials))  # fmt: skip
        elif command == "quit":
            break
        elif command:
            log("unknown_command", command=command)
    server.stop()
    log("stopped")


if __name__ == "__main__":
    main()
