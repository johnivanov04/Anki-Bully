"""Drive one phone client through the Phase 6B interoperability script.

Development only. Starts ``mobile/prototype/spike_server.py``, asks it for a
pairing offer, launches the client command with the offer URI substituted
for ``{uri}``, and plays the desktop's part of the script by watching the
server's JSON log:

* before pairing: ``study``, so the listener stays open when the phone
  reconnects with its new key (a fast phone reconnected before a delayed
  ``study`` reopened it, and the interop script doesn't retry);
* when the phone reports ``unavailable / paused_by_user`` (the client's
  "done" marker): ``revoke``;
* when the client exits: ``quit``.

``--relay`` puts a TCP relay between phone and desktop (the URI points at
it). It records what the handshake negotiated, from the bytes on the wire:
offered and selected TLS versions and cipher suites, PSK key-exchange modes
and whether an ephemeral key share or ServerKeyExchange was sent (forward
secrecy). ``--tamper N`` flips one bit in the Nth application-data record
from the phone, which must kill that connection.

``--impersonate`` runs the server as a fake desktop that knows no keys and
expects every handshake to fail.

Writes ``<out>/server.jsonl``, ``<out>/client.log``, ``<out>/relay.jsonl``
and prints a summary with the checks.
"""

import argparse
import contextlib
import json
import queue
import re
import shlex
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import IO, Any

ROOT = Path(__file__).resolve().parents[2]
SERVER = ROOT / "mobile" / "prototype" / "spike_server.py"

CIPHER_NAMES = {
    0x1301: "TLS_AES_128_GCM_SHA256",
    0x1302: "TLS_AES_256_GCM_SHA384",
    0x1303: "TLS_CHACHA20_POLY1305_SHA256",
    0xCCAC: "TLS_ECDHE_PSK_WITH_CHACHA20_POLY1305_SHA256",
    0xCCAB: "TLS_PSK_WITH_CHACHA20_POLY1305_SHA256",
    0x00A8: "TLS_PSK_WITH_AES_128_GCM_SHA256",
    0x00A9: "TLS_PSK_WITH_AES_256_GCM_SHA384",
    0xC035: "TLS_ECDHE_PSK_WITH_AES_128_CBC_SHA",
    0xC036: "TLS_ECDHE_PSK_WITH_AES_256_CBC_SHA",
    0xD001: "TLS_ECDHE_PSK_WITH_AES_128_GCM_SHA256",
    0x008C: "TLS_PSK_WITH_AES_128_CBC_SHA",
    0x008D: "TLS_PSK_WITH_AES_256_CBC_SHA",
}
EXT_SUPPORTED_VERSIONS, EXT_KEY_SHARE, EXT_PSK, EXT_PSK_MODES = 43, 51, 41, 45


def name(cipher: int) -> str:
    return CIPHER_NAMES.get(cipher, f"0x{cipher:04X}")


# -- TLS handshake parsing (plaintext part only) -----------------------------------------


def _extensions(data: bytes) -> dict[int, bytes]:
    out, i = {}, 0
    while i + 4 <= len(data):
        kind, length = int.from_bytes(data[i : i + 2]), int.from_bytes(data[i + 2 : i + 4])
        out[kind] = data[i + 4 : i + 4 + length]
        i += 4 + length
    return out


def parse_client_hello(body: bytes) -> dict[str, Any]:
    i = 2 + 32  # legacy version, random
    i += 1 + body[i]  # session id
    n = int.from_bytes(body[i : i + 2])
    suites = [int.from_bytes(body[i + 2 + k : i + 4 + k]) for k in range(0, n, 2)]
    i += 2 + n
    i += 1 + body[i]  # compression methods
    ext = _extensions(body[i + 2 :]) if i + 2 <= len(body) else {}
    versions = []
    if EXT_SUPPORTED_VERSIONS in ext:
        raw = ext[EXT_SUPPORTED_VERSIONS][1:]
        versions = [f"0x{int.from_bytes(raw[k : k + 2]):04X}" for k in range(0, len(raw), 2)]
    modes = list(ext.get(EXT_PSK_MODES, b"")[1:])  # 0 psk_ke, 1 psk_dhe_ke
    return {
        "offered_ciphers": [name(c) for c in suites if c not in (0x00FF,) and c & 0x0F0F != 0x0A0A],
        "offered_versions": versions,
        "psk_modes": ["psk_dhe_ke" if m == 1 else "psk_ke" if m == 0 else str(m) for m in modes],
        "offers_key_share": EXT_KEY_SHARE in ext,
        "offers_tls13_psk": EXT_PSK in ext,
        "sni": EXT_SUPPORTED_VERSIONS in ext and 0 in ext,
    }


def parse_server_hello(body: bytes) -> dict[str, Any]:
    i = 2 + 32
    i += 1 + body[i]
    cipher = int.from_bytes(body[i : i + 2])
    i += 3
    ext = _extensions(body[i + 2 :]) if i + 2 <= len(body) else {}
    version = "TLS 1.2"
    if EXT_SUPPORTED_VERSIONS in ext and ext[EXT_SUPPORTED_VERSIONS] == b"\x03\x04":
        version = "TLS 1.3"
    return {
        "selected_cipher": name(cipher),
        "selected_version": version,
        "server_key_share": EXT_KEY_SHARE in ext,  # TLS 1.3: (EC)DHE took place
        "server_accepted_psk": EXT_PSK in ext,
    }


class TlsObserver:
    """Reassembles TLS records in one direction and reports plaintext handshakes."""

    def __init__(self, direction: str, report: "queue.Queue[dict[str, Any]]") -> None:
        self.direction, self.report = direction, report
        self.buffer = b""
        self.app_records = 0
        self.encrypted = False

    def feed(self, data: bytes) -> None:
        self.buffer += data
        while len(self.buffer) >= 5:
            kind, length = self.buffer[0], int.from_bytes(self.buffer[3:5])
            if len(self.buffer) < 5 + length:
                return
            record, self.buffer = self.buffer[5 : 5 + length], self.buffer[5 + length :]
            if kind == 20:  # ChangeCipherSpec: TLS 1.2 encryption starts after it
                self.encrypted = True
            elif kind == 22 and not self.encrypted:
                self._handshake(record)
            elif kind == 23:
                self.app_records += 1
            elif kind == 21 and not self.encrypted:
                self.report.put({"dir": self.direction, "alert": list(record)})

    def _handshake(self, data: bytes) -> None:
        i = 0
        while i + 4 <= len(data):
            kind, length = data[i], int.from_bytes(data[i + 1 : i + 4])
            body = data[i + 4 : i + 4 + length]
            i += 4 + length
            if kind == 1:
                self.report.put({"dir": self.direction, "client_hello": parse_client_hello(body)})
            elif kind == 2:
                hello = parse_server_hello(body)
                self.report.put({"dir": self.direction, "server_hello": hello})
                if hello["selected_version"] == "TLS 1.3":
                    self.encrypted = True  # everything after ServerHello is encrypted
            elif kind == 12:
                # TLS 1.2 ECDHE-PSK: identity hint, then curve and an ephemeral public key.
                hint_len = int.from_bytes(body[0:2])
                params = body[2 + hint_len :]
                curve = int.from_bytes(params[1:3]) if params[:1] == b"\x03" else None
                key_len = params[3] if len(params) > 3 else 0
                self.report.put(
                    {
                        "dir": self.direction,
                        "server_key_exchange": {
                            "named_curve": f"0x{curve:04X}" if curve is not None else None,
                            "ephemeral_public_key_bytes": key_len,
                        },
                    }
                )


def relay(listen_port: int, target: tuple[str, int], log: IO[str], tamper: int | None) -> None:
    reports: queue.Queue[dict[str, Any]] = queue.Queue()

    def writer() -> None:
        while True:
            item = reports.get()
            log.write(json.dumps({"t": round(time.time(), 4), **item}) + "\n")
            log.flush()

    threading.Thread(target=writer, daemon=True).start()
    listener = socket.create_server(("0.0.0.0", listen_port))
    connection = 0
    while True:
        phone, _ = listener.accept()
        connection += 1
        try:
            desktop = socket.create_connection(target, timeout=5)
        except OSError:
            phone.close()
            continue
        reports.put({"connection": connection, "opened": True})
        up = TlsObserver(f"phone->desktop #{connection}", reports)
        down = TlsObserver(f"desktop->phone #{connection}", reports)

        def pump(src: socket.socket, dst: socket.socket, obs: TlsObserver, flip: bool) -> None:
            pending = b""
            try:
                while data := src.recv(65536):
                    if flip and tamper is not None:
                        pending += data
                        out, pending = _maybe_flip(pending, obs, tamper, reports)
                        obs.feed(out)
                        dst.sendall(out)
                    else:
                        obs.feed(data)
                        dst.sendall(data)
            except OSError:
                pass
            for s in (src, dst):
                with contextlib.suppress(OSError):
                    s.shutdown(socket.SHUT_RDWR)

        threading.Thread(target=pump, args=(phone, desktop, up, True), daemon=True).start()
        threading.Thread(target=pump, args=(desktop, phone, down, False), daemon=True).start()


def _maybe_flip(
    data: bytes, obs: TlsObserver, target_record: int, reports: "queue.Queue[dict[str, Any]]"
) -> tuple[bytes, bytes]:
    """Forward whole records; flip a bit in the payload of the chosen app-data record."""
    out = b""
    seen = obs.app_records
    while len(data) >= 5:
        length = int.from_bytes(data[3:5])
        if len(data) < 5 + length:
            break
        record, data = bytearray(data[: 5 + length]), data[5 + length :]
        if record[0] == 23:
            seen += 1
            if seen == target_record:
                record[5 + length // 2] ^= 0x01
                reports.put({"tampered": f"application record {seen}"})
        out += bytes(record)
    return out, data


# -- Harness -----------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--client", required=True, help="command; {uri} is replaced")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=47800)
    parser.add_argument("--relay", type=int, default=0, help="relay port (0: no relay)")
    parser.add_argument("--tamper", type=int, default=None)
    parser.add_argument("--impersonate", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--timeout", type=float, default=240)
    parser.add_argument("--python", default=sys.executable)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    server_cmd = [args.python, str(SERVER), "--port", str(args.port), "--auto-confirm"]
    if args.host:
        server_cmd += ["--host", args.host]
    if args.impersonate:
        server_cmd.append("--impersonate")
    server = subprocess.Popen(
        server_cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, bufsize=1
    )
    assert server.stdin is not None
    assert server.stdout is not None
    events: queue.Queue[dict[str, Any]] = queue.Queue()
    server_log = (args.out / "server.jsonl").open("w")

    def read_server() -> None:
        assert server.stdout is not None
        for line in server.stdout:
            server_log.write(line)
            server_log.flush()
            with contextlib.suppress(json.JSONDecodeError):
                events.put(json.loads(line))

    threading.Thread(target=read_server, daemon=True).start()

    def command(text: str) -> None:
        assert server.stdin is not None
        server.stdin.write(text + "\n")
        server.stdin.flush()

    def wait_event(name_: str, timeout: float = 10) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            event = events.get(timeout=max(0.1, deadline - time.monotonic()))
            if event["event"] == name_:
                return event

    ready = wait_event("ready" if not args.impersonate else "impersonating")
    host, port = ready["host"], ready["port"]
    if args.impersonate:
        uri = f"ankibully://pair?v=1&k={'A' * 27}&h={host}&p={port}"
    else:
        command("study")  # pair during a session: the listener stays open afterwards
        command("pair")
        uri = wait_event("offer")["uri"]
    if args.relay:
        relay_log = (args.out / "relay.jsonl").open("w")
        threading.Thread(
            target=relay, args=(args.relay, (host, port), relay_log, args.tamper), daemon=True
        ).start()
        uri = re.sub(r"&p=\d+", f"&p={args.relay}", uri)

    client_cmd = args.client.replace("{uri}", shlex.quote(uri))
    client_log = (args.out / "client.log").open("w")
    started = time.time()
    client = subprocess.Popen(client_cmd, shell=True, stdout=client_log, stderr=subprocess.STDOUT)
    revoked = False
    while client.poll() is None and time.time() - started < args.timeout:
        try:
            event = events.get(timeout=0.2)
        except queue.Empty:
            continue
        if event["event"] == "signal" and event.get("reason") == "paused_by_user" and not revoked:
            revoked = True
            command("revoke")
    if client.poll() is None:
        client.kill()
        print("client timed out")
    if args.impersonate:
        time.sleep(0.5)  # let the last log line through
        server.kill()
    else:
        command("quit")
    try:
        server.wait(timeout=10)
    except subprocess.TimeoutExpired:
        server.kill()
    server_log.close()
    client_log.close()
    print(f"client exit {client.returncode}; logs in {args.out}")


if __name__ == "__main__":
    main()
