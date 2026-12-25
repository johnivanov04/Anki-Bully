"""A simulated companion phone for tests: synthetic events only, no phone APIs.

It speaks the production protocol (:mod:`anki_bully.core.companion_protocol`)
over TLS-PSK the way the real apps must: it monitors only while the desktop
says ``studying``, tags events with that session's token, keeps them until
acknowledged and resends them after reconnecting. An Android-like phone
reports episodes (``distraction`` / ``cleared``); an iPhone-like phone
reports cumulative usage thresholds (``usage``).

TLS-PSK needs Python 3.13 (Anki 25.07+); tests using this skip elsewhere.
"""

from __future__ import annotations

import queue
import secrets
import socket
import ssl
import threading
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, cast

from anki_bully.core import companion_protocol as protocol
from anki_bully.core.companion_pairing import (
    DeviceCredential,
    confirmation_code,
    offer_id_for,
    secret_from_manual_code,
    tls_psk,
    unb64url,
)
from anki_bully.core.companion_protocol import (
    DESKTOP_MESSAGES,
    PHONE_MESSAGES,
    FrameReader,
    Message,
)
from anki_bully.integration.companion_link import SERVER_NAME, _stdlib_context_class

ANDROID_CAPS = ("phone_use", "cleared")
IPHONE_CAPS = ("usage_threshold",)


def client_context(identity: str, key: bytes) -> ssl.SSLContext:
    """Like the server, it sets no properties (Anki patches ``ssl``)."""
    ctx = _stdlib_context_class()(ssl.PROTOCOL_TLS_CLIENT)
    cast(Any, ctx).set_psk_client_callback(lambda _hint: (identity, key))
    return ctx


@dataclass(frozen=True)
class Ticket:
    host: str
    port: int
    secret: bytes

    @property
    def offer_id(self) -> str:
        return offer_id_for(self.secret)


def parse_uri(uri: str) -> Ticket:
    parsed = urllib.parse.urlsplit(uri)
    assert parsed.scheme == "ankibully"
    assert parsed.netloc == "pair"
    query = dict(urllib.parse.parse_qsl(parsed.query, strict_parsing=True))
    assert query["v"] == "1"
    assert set(query) == {"v", "k", "h", "p"}
    return Ticket(query["h"], int(query["p"]), unb64url(query["k"]))


def manual_ticket(code: str, host: str, port: int) -> Ticket:
    return Ticket(host, port, secret_from_manual_code(code))


@dataclass
class _Pending:
    seq: int
    type: str
    detected_at: float
    session: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class SimulatedPhone:
    def __init__(self, caps: tuple[str, ...] = ANDROID_CAPS) -> None:
        self.caps = caps
        self.credential: DeviceCredential | None = None
        self.address: tuple[str, int] | None = None
        self._sock: ssl.SSLSocket | None = None
        self._lock = threading.RLock()
        self._seq = 0
        self._outbox: list[_Pending] = []
        self.epoch = secrets.token_hex(16)
        self.study_state = "idle"
        self.session: str | None = None
        self.lease_until = float("-inf")
        self.received: queue.Queue[Message | None] = queue.Queue()
        self._opened: list[ssl.SSLSocket] = []
        self.shown_code: str | None = None

    # -- Pairing ---------------------------------------------------------------------------

    def pair(self, ticket: Ticket, *, wait: float = 10.0) -> bool:
        """``True`` once paired; ``False`` if the desktop refused (handshake or answer)."""
        try:
            return self._pair(ticket, wait)
        except (OSError, ssl.SSLError):
            return False

    def _pair(self, ticket: Ticket, wait: float) -> bool:
        self.shown_code = None  # never show a code left over from an earlier attempt
        nonce = secrets.token_hex(16)
        ctx = client_context(ticket.offer_id, tls_psk(ticket.secret))
        with (
            socket.create_connection((ticket.host, ticket.port), timeout=5) as raw,
            ctx.wrap_socket(raw, server_hostname=SERVER_NAME) as sock,
        ):
            sock.settimeout(wait)
            sock.sendall(protocol.encode("pair", PHONE_MESSAGES, v=1, nonce=nonce))
            self.shown_code = confirmation_code(ticket.secret, ticket.offer_id, nonce)
            reader = FrameReader()
            while True:
                try:
                    data = sock.recv(4096)
                except (OSError, ssl.SSLError):
                    return False
                if not data:
                    return False
                for body in reader.feed(data):
                    msg = protocol.decode_body(body, DESKTOP_MESSAGES)
                    if msg.type == "paired":
                        self.credential = DeviceCredential(msg["device"], unb64url(msg["key"]))
                        self.address = (ticket.host, ticket.port)
                        return True

    # -- Connection --------------------------------------------------------------------------

    def connect(self) -> ssl.SSLSocket:
        assert self.credential is not None
        assert self.address is not None
        ctx = client_context(self.credential.device_id, tls_psk(self.credential.key))
        raw = socket.create_connection(self.address, timeout=5)
        sock = ctx.wrap_socket(raw, server_hostname=SERVER_NAME)
        sock.settimeout(0.05)
        inbox: queue.Queue[Message | None] = queue.Queue()
        with self._lock:
            self._sock = sock
            self._opened.append(sock)
            self.received = inbox
            self._send(
                protocol.encode(
                    "hello", PHONE_MESSAGES, v=1, epoch=self.epoch, caps=list(self.caps)
                )
            )
        threading.Thread(target=self._read_loop, args=(sock, inbox), daemon=True).start()
        return sock

    def send_raw(self, data: bytes) -> None:
        with self._lock:
            assert self._sock is not None
            self._sock.sendall(data)

    def drop_connection(self) -> None:
        with self._lock:
            sock, self._sock = self._sock, None
        if sock is not None:
            sock.close()

    def close(self) -> None:
        with self._lock:
            self._sock = None
            opened, self._opened = self._opened, []
        for sock in opened:
            sock.close()

    def _read_loop(self, sock: ssl.SSLSocket, inbox: queue.Queue[Message | None]) -> None:
        reader = FrameReader()
        try:
            while True:
                with self._lock:
                    try:
                        data: bytes | None = sock.recv(4096)
                    except TimeoutError:
                        data = None
                if data is None:
                    time.sleep(0.01)  # let senders take the lock
                    continue
                if not data:
                    break
                for body in reader.feed(data):
                    msg = protocol.decode_body(body, DESKTOP_MESSAGES)
                    self._handle(msg)
                    inbox.put(msg)
        except (OSError, ValueError, protocol.ProtocolError):
            pass
        inbox.put(None)

    def _handle(self, msg: Message) -> None:
        with self._lock:
            if msg.type == "welcome":
                self._outbox = [p for p in self._outbox if p.seq > msg["acked"]]
                for pending in self._outbox:
                    self._send(self._frame(pending))
            elif msg.type == "ack":
                self._outbox = [p for p in self._outbox if p.seq != msg["seq"]]
            elif msg.type == "study":
                self.study_state, self.session = msg["state"], msg.get("session")
                self.lease_until = time.monotonic() + msg["lease"]
                if self.study_state != "studying":
                    self._outbox = [p for p in self._outbox if p.type in ("status", "unpair")]

    # -- Synthetic events --------------------------------------------------------------------

    def pick_up(self) -> bool:
        return self._event("distraction")

    def put_down(self) -> bool:
        return self._event("cleared")

    def usage(self, used_seconds: int) -> bool:
        return self._event("usage", used_s=used_seconds)

    def report_status(self, monitoring: str, reason: str | None = None) -> None:
        extra: dict[str, Any] = {"monitoring": monitoring}
        if reason:
            extra["reason"] = reason
        self._queue(_Pending(0, "status", time.monotonic(), extra=extra))

    def unpair(self) -> None:
        self._queue(_Pending(0, "unpair", time.monotonic()))

    def heartbeat(self) -> None:
        with self._lock:
            self._send(protocol.encode("hb", PHONE_MESSAGES))

    def monitoring_allowed(self) -> bool:
        with self._lock:
            return (
                self.study_state == "studying"
                and self.session is not None
                and time.monotonic() < self.lease_until
            )

    def send_event_for(self, session: str, kind: str = "distraction", **extra: Any) -> int:
        """Send an event tagged with any session (to test stale and forged events)."""
        with self._lock:
            self._seq += 1
            pending = _Pending(self._seq, kind, time.monotonic(), session, dict(extra))
            self._send(self._frame(pending))
            return self._seq

    def resend(self, seq: int, kind: str = "distraction", session: str | None = None) -> None:
        """Send a frame with an old sequence number again (a replay)."""
        with self._lock:
            self._send(self._frame(_Pending(seq, kind, time.monotonic(), session or self.session)))

    def _event(self, kind: str, **extra: Any) -> bool:
        with self._lock:
            if not self.monitoring_allowed():
                return False
            self._queue(_Pending(0, kind, time.monotonic(), self.session, dict(extra)))
            return True

    def _queue(self, pending: _Pending) -> None:
        with self._lock:
            self._seq += 1
            pending.seq = self._seq
            self._outbox.append(pending)
            self._send(self._frame(pending))

    def _frame(self, p: _Pending) -> bytes:
        if p.type in ("distraction", "cleared", "usage"):
            age = max(0, int((time.monotonic() - p.detected_at) * 1000))
            return protocol.encode(
                p.type, PHONE_MESSAGES, seq=p.seq, age_ms=age, session=p.session, **p.extra
            )
        return protocol.encode(p.type, PHONE_MESSAGES, seq=p.seq, **p.extra)

    def _send(self, frame: bytes) -> None:
        with self._lock:
            sock = self._sock
            if sock is None:
                return
            try:
                sock.sendall(frame)
            except OSError:
                self._sock = None

    def unacked(self) -> int:
        with self._lock:
            return len(self._outbox)

    def wait_for(self, kind: str, timeout: float = 5.0, **fields: object) -> Message:
        deadline = time.monotonic() + timeout
        while True:
            msg = self.received.get(timeout=max(0.01, deadline - time.monotonic()))
            if msg is None:
                raise ConnectionError("closed")
            if msg.type == kind and all(msg.get(k) == v for k, v in fields.items()):
                return msg

    def wait_closed(self, timeout: float = 5.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            try:
                msg = self.received.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty:
                return False
            if msg is None:
                return True
        return False


def wait_until(condition: Callable[[], object], timeout: float = 5.0) -> bool:
    """Poll a condition (link threads are real; tests can't use the fake clock for them)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())
