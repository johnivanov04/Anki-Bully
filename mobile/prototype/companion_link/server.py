"""Desktop listener (prototype): TLS-PSK connections feeding the hub.

Production would run this on worker threads and hand signals to Qt's main
thread (``mw.taskman.run_on_main``); here a callback receives them.

**When it listens (Phase 6B decision).** The listening socket exists only
while a pairing offer is live or a study session is active. It closes on
breaks, at the end of the session, when the feature is turned off and on
shutdown; the same port is reused when it reopens, so a paired phone finds
it again. ``start()`` only starts the timer thread; nothing listens until
``begin_pairing()`` or ``set_study_state("studying")``.

**Who may connect.** Only peers on the local network: loopback, private
(RFC 1918 / unique-local) and link-local addresses. Anything else is closed
before the TLS handshake. No port forwarding, UPnP or internet exposure.

**One owner per connection.** An OpenSSL connection must not be used by two
threads at once, so each connection's thread does all of its reads and
writes. Other threads (study-state changes, revocation, shutdown) only put
frames, or a hang-up, in its outbox; the owner polls the socket with a short
timeout and flushes the outbox between reads.

**A full handshake every time.** Each connection gets a new server
``SSLContext``, so there is no session cache or ticket key to resume from.
A resumed TLS session skips the PSK callback, which would leave the desktop
unable to tell which phone is connecting (Apple's TLS 1.2 client resumes
sessions: found in the 6B macOS spike). Python offers no way to turn
resumption off without setting context properties, which recurse inside
Anki (see tls.py).

Limits: ``HANDSHAKE_TIMEOUT_SECONDS`` per handshake, ``MAX_CONNECTIONS``
open connections, ``MAX_FRAMES_PER_SECOND`` frames per connection, 1 KiB
frames, and silence for ``read_timeout`` hangs up. Violations close the
connection.
"""

import contextlib
import ipaddress
import queue
import socket
import ssl
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from . import protocol, tls
from .hub import CompanionHub, PhoneSignal
from .pairing import (
    CredentialStore,
    DeviceCredential,
    OfferBook,
    PairingOffer,
    b64url,
    confirmation_code,
    tls_psk,
)
from .protocol import DESKTOP_MESSAGES, PHONE_MESSAGES, FrameReader, Message, ProtocolError

MAX_CONNECTIONS = 4
MAX_FRAMES_PER_SECOND = 20
CONFIRM_TIMEOUT_SECONDS = 60.0
POLL_SECONDS = 0.1

_HANG_UP = b""


def is_local_peer(address: str) -> bool:
    """Loopback, private or link-local: the only peers the listener talks to."""
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_link_local or (ip.is_private and not ip.is_unspecified)


@dataclass(frozen=True)
class ConnectionInfo:
    """What a handshake negotiated, for diagnostics (never logged with identities)."""

    kind: str  # "pairing" or "device"
    version: str
    cipher: str
    peer_is_ipv6: bool


class ListenerError(Exception):
    """The listening socket couldn't be opened (port taken, no such address, ...)."""


class _Connection:
    """A TLS socket and the outbox its owning thread flushes."""

    def __init__(self, sock: ssl.SSLSocket) -> None:
        self.sock = sock
        self.outbox: queue.SimpleQueue[bytes] = queue.SimpleQueue()

    def post(self, frame: bytes) -> None:
        self.outbox.put(frame)

    def hang_up(self, farewell: bytes | None = None) -> None:
        if farewell is not None:
            self.outbox.put(farewell)
        self.outbox.put(_HANG_UP)


class _HungUpError(Exception):
    pass


class DesktopServer:
    def __init__(
        self,
        hub: CompanionHub,
        credentials: CredentialStore,
        offers: OfferBook,
        *,
        confirm: Callable[[str], bool],
        on_signal: Callable[[PhoneSignal], None],
        on_connection: Callable[[ConnectionInfo], None] | None = None,
        host: str = "127.0.0.1",
        port: int = 0,
        read_timeout: float = 90.0,
        local_only: bool = True,
    ) -> None:
        self._hub = hub
        self._credentials = credentials
        self._offers = offers
        self._confirm = confirm  # production: a non-modal "Does your phone show 123 456?" prompt
        self._on_signal = on_signal
        self._on_connection = on_connection
        self._host = host
        self.port = port  # 0: pick a free port the first time, then keep it
        self._read_timeout = read_timeout
        self._local_only = local_only
        self._lock = threading.RLock()  # guards everything below
        self._live: dict[str, _Connection] = {}
        self._all: set[_Connection] = set()
        self._count = 0
        self._identity = threading.local()  # PSK identity seen by this thread's handshake
        self._listener: socket.socket | None = None
        self._threads: list[threading.Thread] = []
        self._stopping = threading.Event()

    # -- Lifecycle -----------------------------------------------------------------

    def start(self) -> None:
        """Self-test TLS and start the timer; nothing listens yet."""
        tls.self_test()
        self._spawn(self._tick_loop)

    def stop(self) -> None:
        """Close the listener and every connection (each owner exits within a poll)."""
        self._stopping.set()
        with self._lock:
            self._close_listener()
        for thread in list(self._threads):
            thread.join(timeout=5)

    @property
    def listening(self) -> bool:
        with self._lock:
            return self._listener is not None

    def begin_pairing(self) -> PairingOffer:
        with self._lock:
            self._open_listener()
            return self._offers.create(self._host, self.port)

    def set_study_state(self, state: str) -> None:
        with self._lock:
            if state == "studying":
                self._open_listener()
            frames = self._hub.set_study_state(state)
            for device_id, frame in frames.items():
                conn = self._live.get(device_id)
                if conn is not None:
                    conn.post(frame)
            if state != "studying":
                bye = protocol.encode("bye", DESKTOP_MESSAGES, reason="session_end")
                for conn in self._live.values():
                    conn.hang_up(bye)
                if not self._offers.live():
                    self._close_listener()

    def revoke(self, device_id: str) -> None:
        """Forget a phone: its key is deleted and any live connection is closed."""
        with self._lock:
            self._credentials.revoke(device_id)
            signals = self._forget(device_id)
        self._emit(signals)

    def _forget(self, device_id: str) -> list[PhoneSignal]:
        signals = self._hub.forget(device_id)
        conn = self._live.pop(device_id, None)
        if conn is not None:
            conn.hang_up(protocol.encode("bye", DESKTOP_MESSAGES, reason="unpaired"))
        return signals

    def _open_listener(self) -> None:
        if self._listener is not None:
            return
        try:
            family = socket.AF_INET6 if ":" in self._host else socket.AF_INET
            listener = socket.create_server((self._host, self.port), family=family, backlog=4)
        except OSError as e:
            raise ListenerError(type(e).__name__) from e
        listener.settimeout(POLL_SECONDS)
        self._listener = listener
        self.port = listener.getsockname()[1]
        self._spawn(self._accept_loop, listener)

    def _close_listener(self) -> None:
        listener, self._listener = self._listener, None
        if listener is not None:
            # Linux keeps a listening socket open, still accepting connections, while another
            # thread waits on it, so close() alone left it listening for up to a poll and made
            # reopening the same port fail with "address in use" (measured in 6B). shutdown()
            # stops it listening at once; macOS refuses it on a listening socket (ENOTCONN),
            # where close() is already immediate.
            with contextlib.suppress(OSError):
                listener.shutdown(socket.SHUT_RDWR)
            listener.close()
        for conn in self._all:
            conn.hang_up()

    # -- Threads ---------------------------------------------------------------------

    def _spawn(self, target: Callable[..., None], *args: object) -> None:
        thread = threading.Thread(target=target, args=args, daemon=True)
        self._threads = [t for t in self._threads if t.is_alive()]
        self._threads.append(thread)
        thread.start()

    def _accept_loop(self, listener: socket.socket) -> None:
        while not self._stopping.is_set():
            try:
                sock, address = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return  # closed
            with self._lock:
                closed = self._listener is not listener
                full = self._count >= MAX_CONNECTIONS
                remote = self._local_only and not is_local_peer(address[0])
                if closed or full or remote:
                    sock.close()
                    continue
                self._count += 1
            self._spawn(self._serve, sock, ":" in address[0])

    def _tick_loop(self) -> None:
        while not self._stopping.wait(1.0):
            with self._lock:
                signals = self._hub.tick()
                for device_id, frame in self._hub.due_renewals().items():
                    conn = self._live.get(device_id)
                    if conn is not None:
                        conn.post(frame)
                if (
                    self._listener is not None
                    and self._hub.study_state != "studying"
                    and not self._offers.live()
                    and not self._all
                ):
                    self._close_listener()  # the pairing window ended
            self._emit(signals)

    def _psk_for(self, identity: str) -> bytes | None:
        self._identity.value = identity
        with self._lock:
            if identity.startswith("p."):
                offer = self._offers.peek(identity)
                return tls_psk(offer.secret) if offer else None
            credential = self._credentials.get(identity)
            return tls_psk(credential.key) if credential else None

    def _serve(self, sock: socket.socket, ipv6: bool) -> None:
        """Owner thread of one connection, from handshake to close."""
        tls_sock: ssl.SSLSocket | None = None
        conn: _Connection | None = None
        try:
            sock.settimeout(tls.HANDSHAKE_TIMEOUT_SECONDS)
            self._identity.value = None
            context = tls.server_context(self._psk_for)  # fresh: nothing to resume
            tls_sock = context.wrap_socket(sock, server_side=True)
            identity: str | None = self._identity.value  # set by _psk_for on this thread
            if identity is None:
                return  # no PSK callback ran (a resumption): never guess who it is
            # (Not ``session_reused``: OpenSSL also sets it for TLS 1.3 external PSKs.)
            kind = "pairing" if identity.startswith("p.") else "device"
            if self._on_connection is not None:
                cipher = tls_sock.cipher()
                info = ConnectionInfo(
                    kind, tls_sock.version() or "?", cipher[0] if cipher else "?", ipv6
                )
                with contextlib.suppress(Exception):
                    self._on_connection(info)
            tls_sock.settimeout(POLL_SECONDS)
            conn = _Connection(tls_sock)
            with self._lock:
                self._all.add(conn)
            if kind == "pairing":
                self._pair(conn, identity)
            else:
                self._device_session(conn, identity)
        except (OSError, ssl.SSLError, ProtocolError, _HungUpError):
            pass  # production logs the exception type only
        finally:
            with self._lock:
                self._count -= 1
                if conn is not None:
                    self._all.discard(conn)
            with contextlib.suppress(OSError):
                (tls_sock or sock).close()

    def _messages(self, conn: _Connection, idle_limit: float) -> Iterator[Message]:
        """Read messages; flush the outbox between reads; stop on hang-up or silence."""
        reader = FrameReader()
        window_start, count = time.monotonic(), 0
        last_heard = time.monotonic()
        while True:
            self._flush(conn)
            if self._stopping.is_set():
                raise _HungUpError
            try:
                data = conn.sock.recv(4096)
            except TimeoutError:
                if time.monotonic() - last_heard > idle_limit:
                    raise _HungUpError from None
                continue
            if not data:
                return
            last_heard = time.monotonic()
            for body in reader.feed(data):
                if last_heard - window_start >= 1.0:
                    window_start, count = last_heard, 0
                count += 1
                if count > MAX_FRAMES_PER_SECOND:
                    raise ProtocolError("flooding")
                yield protocol.decode_body(body, PHONE_MESSAGES)

    def _flush(self, conn: _Connection) -> None:
        while True:
            try:
                frame = conn.outbox.get_nowait()
            except queue.Empty:
                return
            if frame == _HANG_UP:
                raise _HungUpError
            conn.sock.sendall(frame)

    def _pair(self, conn: _Connection, offer_id: str) -> None:
        with self._lock:
            offer = self._offers.consume(offer_id)
        if offer is None:
            return  # used or expired meanwhile
        message = next(self._messages(conn, CONFIRM_TIMEOUT_SECONDS), None)
        if message is None or message.type != "pair" or message["v"] != protocol.PROTOCOL_VERSION:
            return
        code = confirmation_code(offer.secret, offer_id, message["nonce"])
        if not self._confirm(code):
            return
        credential = DeviceCredential.new()
        with self._lock:
            signals: list[PhoneSignal] = []
            for old in self._credentials.replace(credential):  # one phone per profile
                signals += self._forget(old)
        self._emit(signals)
        conn.sock.sendall(
            protocol.encode("paired", DESKTOP_MESSAGES, device=credential.device_id,
                            key=b64url(credential.key))
        )  # fmt: skip

    def _device_session(self, conn: _Connection, device_id: str) -> None:
        with self._lock:
            old = self._live.get(device_id)
            if old is not None:
                old.hang_up(protocol.encode("bye", DESKTOP_MESSAGES, reason="replaced"))
            self._live[device_id] = conn
            self._hub.on_connect(device_id)
        try:
            for message in self._messages(conn, self._read_timeout):
                with self._lock:
                    if self._live.get(device_id) is not conn:
                        continue  # replaced or revoked: the next flush says goodbye
                    outcome = self._hub.on_message(device_id, message)
                for frame in outcome.replies:
                    conn.post(frame)
                self._emit(outcome.signals)
                if outcome.close:
                    conn.hang_up()
        finally:
            with self._lock:
                if self._live.get(device_id) is conn:
                    del self._live[device_id]
                    self._hub.on_disconnect(device_id)

    def _emit(self, signals: list[PhoneSignal]) -> None:
        for signal in signals:
            with contextlib.suppress(Exception):  # a consumer bug must never take the link down
                self._on_signal(signal)
