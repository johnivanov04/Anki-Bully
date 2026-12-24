"""A simulated companion phone: synthetic events only, no real phone APIs.

It behaves the way the real apps must:

* It monitors only while the desktop says ``studying`` and only produces
  events tagged with that session's token; on ``break`` or ``idle`` it
  stops and drops anything unsent.
* Every event has a sequence number and stays in an outbox until the
  desktop acknowledges it, so a dropped connection loses nothing: after
  reconnecting, unacknowledged events are resent with their age recomputed.
* A new process (``restart()``) gets a new random epoch; the desktop then
  knows earlier unsent events are gone.
"""

import queue
import secrets
import socket
import ssl
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from . import protocol, tls
from .pairing import (
    DeviceCredential,
    PairingTicket,
    confirmation_code,
    parse_pairing_uri,
    secret_from_manual_code,
    tls_psk,
    unb64url,
)
from .protocol import DESKTOP_MESSAGES, PHONE_MESSAGES, FrameReader, Message

PAIRING_WAIT_SECONDS = 65.0  # longer than the desktop's confirmation window


@dataclass
class _Pending:
    seq: int
    type: str
    detected_at: float
    session: str | None = None
    extra: dict[str, str] | None = None


class SimulatedPhone:
    def __init__(
        self,
        caps: tuple[str, ...] = ("phone_use", "cleared"),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.caps = caps
        self._clock = clock
        self.credential: DeviceCredential | None = None
        self._address: tuple[str, int] | None = None
        self._sock: ssl.SSLSocket | None = None
        self._lock = threading.RLock()
        self._seq = 0
        self._outbox: list[_Pending] = []
        self.epoch = secrets.token_hex(16)
        self.study_state = "idle"
        self.lease_until = float("-inf")  # monitoring stops when the desktop stops renewing
        self.session: str | None = None
        self.received: queue.Queue[Message | None] = queue.Queue()  # None = connection closed
        self._opened: list[ssl.SSLSocket] = []

    # -- Pairing -------------------------------------------------------------------

    def pair(self, uri: str, show_code: Callable[[str], None]) -> bool:
        """Scan the QR code, show the confirmation code, and wait for the desktop."""
        return self.pair_ticket(parse_pairing_uri(uri), show_code)

    def pair_manually(
        self, code: str, host: str, port: int, show_code: Callable[[str], None]
    ) -> bool:
        """Pairing without a camera: the user types the code and the desktop's address."""
        return self.pair_ticket(PairingTicket(host, port, secret_from_manual_code(code)), show_code)

    def pair_ticket(self, ticket: PairingTicket, show_code: Callable[[str], None]) -> bool:
        nonce = secrets.token_hex(16)
        ctx = tls.client_context(ticket.offer_id, tls_psk(ticket.secret))
        with (
            socket.create_connection((ticket.host, ticket.port), timeout=5) as raw,
            ctx.wrap_socket(raw, server_hostname=tls.SERVER_NAME) as sock,
        ):
            sock.settimeout(PAIRING_WAIT_SECONDS)
            sock.sendall(protocol.encode("pair", PHONE_MESSAGES, v=1, nonce=nonce))
            show_code(confirmation_code(ticket.secret, ticket.offer_id, nonce))
            reader = FrameReader()
            while True:
                data = sock.recv(4096)
                if not data:
                    return False  # the user declined, or the offer was gone
                for body in reader.feed(data):
                    msg = protocol.decode_body(body, DESKTOP_MESSAGES)
                    if msg.type == "paired":
                        self.credential = DeviceCredential(msg["device"], unb64url(msg["key"]))
                        self._address = (ticket.host, ticket.port)
                        return True

    # -- Connection ----------------------------------------------------------------

    def connect(self) -> None:
        assert self.credential is not None
        assert self._address is not None
        ctx = tls.client_context(self.credential.device_id, tls_psk(self.credential.key))
        raw = socket.create_connection(self._address, timeout=5)
        sock = ctx.wrap_socket(raw, server_hostname=tls.SERVER_NAME)
        sock.settimeout(0.05)  # short polls, so sends from other threads can interleave
        inbox: queue.Queue[Message | None] = queue.Queue()  # one per connection
        with self._lock:
            self._sock = sock
            self._opened.append(sock)
            self.received = inbox
            self._send(protocol.encode("hello", PHONE_MESSAGES, v=1, epoch=self.epoch,
                                       caps=list(self.caps)))  # fmt: skip
        threading.Thread(target=self._read_loop, args=(sock, inbox), daemon=True).start()

    def drop_connection(self) -> None:
        """Simulate Wi-Fi loss: the socket dies, the outbox survives."""
        with self._lock:
            sock, self._sock = self._sock, None
        if sock is not None:
            sock.close()

    def restart(self) -> None:
        """Simulate the app being killed and relaunched: memory (outbox) is lost."""
        self.drop_connection()
        with self._lock:
            self._outbox.clear()
            self._seq = 0
            self.epoch = secrets.token_hex(16)
            self.study_state, self.session = "idle", None

    def close(self) -> None:
        """Close every socket this phone opened (test teardown)."""
        with self._lock:
            self._sock = None
            opened, self._opened = self._opened, []
        for sock in opened:
            sock.close()

    def _read_loop(self, sock: ssl.SSLSocket, inbox: "queue.Queue[Message | None]") -> None:
        reader = FrameReader()
        try:
            while True:
                with self._lock:  # one thread at a time uses the TLS connection
                    try:
                        data = sock.recv(4096)
                    except TimeoutError:
                        data = None
                if data is None:
                    # Python's locks aren't fair: without a pause outside the lock this
                    # loop can take it straight back and starve senders for seconds.
                    time.sleep(0.01)
                    continue
                if not data:
                    break
                for body in reader.feed(data):
                    msg = protocol.decode_body(body, DESKTOP_MESSAGES)
                    self._handle(msg)
                    inbox.put(msg)
        except (OSError, ValueError, protocol.ProtocolError):
            pass  # closed (by either side) or garbage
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
                self.lease_until = self._clock() + msg["lease"]
                if self.study_state != "studying":
                    # Stop monitoring; drop unsent events (data minimisation).
                    self._outbox = [p for p in self._outbox if p.type in ("status", "unpair")]

    # -- Synthetic events ----------------------------------------------------------

    def pick_up(self) -> bool:
        return self._event("distraction")

    def put_down(self) -> bool:
        return "cleared" in self.caps and self._event("cleared")

    def report_status(self, monitoring: str, reason: str | None = None) -> None:
        extra = {"monitoring": monitoring} | ({"reason": reason} if reason else {})
        self._queue(_Pending(0, "status", self._clock(), extra=extra))

    def monitoring_allowed(self) -> bool:
        """Studying, with a session token, and the desktop's lease hasn't run out."""
        with self._lock:
            return (
                self.study_state == "studying"
                and self.session is not None
                and self._clock() < self.lease_until
            )

    def screen_off(self) -> None:
        """Confirmed screen off: the phone can't be in use."""
        self.report_status("dormant")

    def screen_on(self) -> None:
        self.report_status("active")

    def heartbeat(self) -> None:
        with self._lock:
            self._send(protocol.encode("hb", PHONE_MESSAGES))

    def unpair(self) -> None:
        self._queue(_Pending(0, "unpair", self._clock()))

    def _event(self, kind: str) -> bool:
        with self._lock:
            if not self.monitoring_allowed():
                return False  # never monitors outside a live study session
            self._queue(_Pending(0, kind, self._clock(), self.session))
            return True

    def _queue(self, pending: _Pending) -> None:
        with self._lock:
            self._seq += 1
            pending.seq = self._seq
            self._outbox.append(pending)
            self._send(self._frame(pending))

    def _frame(self, p: _Pending) -> bytes:
        if p.type in ("distraction", "cleared"):
            age = max(0, int((self._clock() - p.detected_at) * 1000))
            return protocol.encode(p.type, PHONE_MESSAGES, seq=p.seq, age_ms=age, session=p.session)
        return protocol.encode(p.type, PHONE_MESSAGES, seq=p.seq, **(p.extra or {}))

    def _send(self, frame: bytes) -> None:
        with self._lock:
            sock = self._sock
            if sock is None:
                return  # offline: stays in the outbox
            try:
                sock.sendall(frame)
            except OSError:
                self._sock = None

    def unacked(self) -> int:
        with self._lock:
            return len(self._outbox)

    def wait_for(self, kind: str, timeout: float = 5.0, **fields: object) -> Message:
        """Test helper: the next received message of this type (and these field values)."""
        deadline = time.monotonic() + timeout
        while True:
            msg = self.received.get(timeout=max(0.01, deadline - time.monotonic()))
            if msg is None:
                raise ConnectionError("closed")
            if msg.type == kind and all(msg.get(k) == v for k, v in fields.items()):
                return msg
