"""The phone companion's local listener: TLS with a pre-shared key, on worker threads.

This is the only module in the add-on that uses ``socket`` or ``ssl`` (a
test enforces it, and that it only listens: it never opens a connection to
anything). It imports nothing from Anki or Qt; :mod:`.companion` wires it in.

**When it listens.** The listening socket exists only while a pairing offer
is live or a study session is active (``studying``). It closes on breaks, at
the end of the session, when the feature is turned off, on profile changes
and on shutdown. :meth:`CompanionLink.start` only starts a timer thread;
nothing listens until :meth:`begin_pairing` or ``set_study_state("studying")``.
The same port is reused when it reopens, so the paired phone finds it again.

**Where.** It binds to this computer's address on the local network (the
interface the operating system would route a private address through), not
to every interface, and only talks to loopback, private and link-local
peers; anything else is closed before the TLS handshake. No port forwarding,
UPnP, discovery or internet exposure. Finding the address uses a UDP
socket's ``connect``, which only asks the routing table: nothing is sent.

**TLS.** TLS 1.2 ``ECDHE-PSK-CHACHA20-POLY1305`` (what Android's Bouncy Castle
client and Apple's Network.framework negotiate) or TLS 1.3 with (EC)DHE PSK:
both forward secret, both authenticated encryption. Plain-PSK suites and
certificates are refused; the server has no certificate. Each connection
gets a new context, so nothing can be resumed: a resumed session would skip
the PSK lookup that identifies the phone.

Inside Anki, ``ssl.SSLContext`` is replaced by truststore's class (so sync
can use the system certificates) and the stdlib class's property setters
then recurse. So the link takes the original stdlib class from the MRO, sets
no properties, and configures it only through methods. It never undoes the
replacement, which would change Anki's own sync connections.

**Threads.** One accept thread, one timer thread and one owner thread per
connection, which does all reads and writes of its socket (OpenSSL objects
mustn't be shared). Other threads only queue frames or a hang-up for it.
Everything the hub sees is guarded by one lock.

**Limits.** :data:`HANDSHAKE_TIMEOUT_SECONDS` per handshake,
:data:`MAX_CONNECTIONS` at once, :data:`MAX_FRAMES_PER_SECOND` per
connection, 1 KiB frames (``core/companion_protocol.py``), silence for
``read_timeout`` hangs up, and after :data:`MAX_FAILED_HANDSHAKES` failed
handshakes within a minute new connections are refused for a minute.

Logs name exception types and fixed words only: never keys, codes, device
identifiers or peer addresses.

Consolidated from the Phase 6A/6B prototype (``mobile/prototype``), whose
interoperability with real Android and iPhone clients was measured in 6B.1.
"""

from __future__ import annotations

import contextlib
import ipaddress
import logging
import queue
import socket
import ssl
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any, cast

from ..core import companion_protocol as protocol
from ..core.companion_hub import CompanionHub, HubStatus, PhoneSignal
from ..core.companion_pairing import (
    CredentialStore,
    DeviceCredential,
    OfferBook,
    PairingOffer,
    b64url,
    confirmation_code,
    tls_psk,
)
from ..core.companion_protocol import (
    DESKTOP_MESSAGES,
    PHONE_MESSAGES,
    FrameReader,
    Message,
    ProtocolError,
)

TLS12_CIPHERS = "ECDHE-PSK-CHACHA20-POLY1305"
HANDSHAKE_TIMEOUT_SECONDS = 5.0
MAX_CONNECTIONS = 4
MAX_FRAMES_PER_SECOND = 20
MAX_FAILED_HANDSHAKES = 20
"""Within :data:`FAILURE_WINDOW_SECONDS`; then new connections are refused for that long."""
FAILURE_WINDOW_SECONDS = 60.0
CONFIRM_TIMEOUT_SECONDS = 60.0
POLL_SECONDS = 0.1
JOIN_SECONDS = 2.0
SERVER_NAME = "anki-bully.invalid"
"""Passed as ``server_hostname`` by the self-test client; never resolved."""
_ROUTE_PROBE = ("10.255.255.254", 9)
"""A private address: asking the routing table how to reach it names the LAN interface."""

_HANG_UP = b""

Confirm = Callable[[str], bool]
"""Shows the 6-digit code and waits (bounded) for the user's answer; called on a link thread."""


class TlsUnavailableError(Exception):
    """This Python can't do TLS with external pre-shared keys (needs 3.13+)."""


class ListenerError(Exception):
    """The listening socket couldn't be opened (port taken, no such address, ...)."""


def tls_available() -> bool:
    try:
        _stdlib_context_class()
    except TlsUnavailableError:
        return False
    return True


def _stdlib_context_class() -> type[ssl.SSLContext]:
    """The ``ssl`` module's own ``SSLContext``, even after truststore replaced it."""
    if not getattr(ssl, "HAS_PSK", False) or not hasattr(ssl.SSLContext, "set_psk_server_callback"):
        raise TlsUnavailableError("TLS-PSK needs Python 3.13+ built with PSK support")
    for cls in ssl.SSLContext.__mro__:
        if cls.__module__ == "ssl" and cls.__name__ == "SSLContext":
            return cls
    raise TlsUnavailableError("the ssl module's SSLContext is not in the MRO")


def server_context(lookup: Callable[[str], bytes | None]) -> ssl.SSLContext:
    """A server context that authenticates clients only by PSK identity and key.

    ``lookup(identity)`` returns the PSK for a known identity, or ``None``;
    unknown identities get an empty key, which makes the handshake fail.
    """
    ctx = _stdlib_context_class()(ssl.PROTOCOL_TLS_SERVER)
    ctx.set_ciphers(TLS12_CIPHERS)  # TLS 1.2 list only; TLS 1.3 suites are unaffected

    def callback(identity: str | None) -> bytes:
        if not identity or len(identity) > 64:
            return b""
        try:
            return lookup(identity) or b""
        except Exception:  # a lookup bug must fail the handshake, not crash the thread
            return b""

    cast(Any, ctx).set_psk_server_callback(callback)  # 3.13+; checked above
    return ctx


def self_test() -> str:
    """Handshake in memory with a throwaway key; returns the negotiated version.

    Run when the link starts, so a Python or OpenSSL that can't do this
    reports "unavailable" instead of failing when the phone connects.
    """
    import secrets

    key = secrets.token_bytes(32)
    server = server_context(lambda ident: key if ident == "self-test" else None)
    client = _stdlib_context_class()(ssl.PROTOCOL_TLS_CLIENT)
    cast(Any, client).set_psk_client_callback(lambda _hint: ("self-test", key))
    bios = [ssl.MemoryBIO() for _ in range(4)]
    c = client.wrap_bio(bios[0], bios[1], server_side=False, server_hostname=SERVER_NAME)
    s = server.wrap_bio(bios[2], bios[3], server_side=True)
    done: set[str] = set()
    for _ in range(8):
        for name, obj in (("c", c), ("s", s)):
            if name not in done:
                try:
                    obj.do_handshake()
                    done.add(name)
                except ssl.SSLWantReadError:
                    pass
        bios[2].write(bios[1].read())
        bios[0].write(bios[3].read())
        if len(done) == 2:
            return c.version() or "unknown"
    raise TlsUnavailableError("self-test handshake did not complete")


def is_local_peer(address: str) -> bool:
    """Loopback, private or link-local: the only peers the listener talks to."""
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return ip.is_loopback or ip.is_link_local or (ip.is_private and not ip.is_unspecified)


def local_address() -> str | None:
    """This computer's address on the local network, or ``None`` if it has none.

    A UDP socket's ``connect`` only picks a route (no packet is sent). The
    result counts only if it's a private or link-local address.
    """
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(_ROUTE_PROBE)
        address = str(probe.getsockname()[0])
    except OSError:
        return None
    finally:
        probe.close()
    ip = ipaddress.ip_address(address)
    if ip.is_loopback or ip.is_unspecified or not (ip.is_private or ip.is_link_local):
        return None
    return address


@dataclass(frozen=True)
class ConnectionInfo:
    """What a handshake negotiated, for diagnostics (never with identities or addresses)."""

    kind: str  # "pairing" or "device"
    version: str
    cipher: str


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


class CompanionLink:
    """The listener and its connections, feeding one :class:`CompanionHub`.

    Callbacks run on link threads and must be quick and thread-safe:
    ``on_signals`` (validated phone signals, in order), ``on_paired`` (persist
    a new credential; raising aborts the pairing), ``on_unpaired`` (the phone
    asked to be forgotten) and ``on_change`` (connection or status changed).
    """

    def __init__(
        self,
        hub: CompanionHub,
        credentials: CredentialStore,
        offers: OfferBook,
        *,
        confirm: Confirm,
        on_signals: Callable[[list[PhoneSignal]], None],
        on_paired: Callable[[DeviceCredential], None],
        on_unpaired: Callable[[str], None],
        on_change: Callable[[], None],
        logger: logging.Logger,
        host: str,
        port: int,
        read_timeout: float = 90.0,
        local_only: bool = True,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._hub = hub
        self._credentials = credentials
        self._offers = offers
        self._confirm = confirm
        self._on_signals = on_signals
        self._on_paired = on_paired
        self._on_unpaired = on_unpaired
        self._on_change = on_change
        self._logger = logger
        self._host = host
        self.port = port
        self._read_timeout = read_timeout
        self._local_only = local_only
        self._clock = clock
        self._lock = threading.RLock()  # guards everything below and the hub
        self._live: dict[str, _Connection] = {}
        self._all: set[_Connection] = set()
        self._count = 0
        self._pairing = 0  # pairings waiting for confirmation
        self._failures: deque[float] = deque()
        self._identity = threading.local()  # PSK identity seen by this thread's handshake
        self._listener: socket.socket | None = None
        self._threads: list[threading.Thread] = []
        self._stopping = threading.Event()
        self.last_connection: ConnectionInfo | None = None
        self.listen_error: str | None = None

    # -- Lifecycle -------------------------------------------------------------------------

    def start(self) -> None:
        """Self-test TLS and start the timer; nothing listens yet."""
        self_test()
        self._spawn(self._tick_loop, "anki-bully-companion-timer")

    def stop(self) -> None:
        """Close the listener and every connection, and wait (briefly) for the threads."""
        self._stopping.set()
        with self._lock:
            bye = protocol.encode("bye", DESKTOP_MESSAGES, reason="disabled")
            for conn in list(self._live.values()):
                conn.hang_up(bye)
            self._close_listener()
        deadline = time.monotonic() + JOIN_SECONDS
        for thread in list(self._threads):
            if thread is not threading.current_thread():
                thread.join(timeout=max(0.0, deadline - time.monotonic()))

    @property
    def listening(self) -> bool:
        with self._lock:
            return self._listener is not None

    @property
    def threads_alive(self) -> int:
        return sum(1 for t in self._threads if t.is_alive())

    def status(self) -> HubStatus:
        with self._lock:
            return self._hub.status()

    def episode_started_at(self) -> float | None:
        with self._lock:
            return self._hub.episode_started_at()

    def begin_pairing(self) -> PairingOffer:
        """Open the listener (if needed) and create a fresh single-use offer."""
        with self._lock:
            self._open_listener()
            return self._offers.create(self._host, self.port)

    def cancel_pairing(self) -> None:
        with self._lock:
            self._offers.discard()
            self._close_if_idle()

    def current_offer(self) -> PairingOffer | None:
        with self._lock:
            return self._offers.current()

    def set_study_state(self, state: str) -> None:
        with self._lock:
            if state == self._hub.study_state:
                return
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
                self._close_if_idle()
        self._changed()

    def revoke(self) -> str | None:
        """Forget the paired phone: its key is dropped and a live connection closed.

        Returns the identifier that was revoked (the caller deletes it from disk).
        """
        with self._lock:
            current = self._credentials.current
            if current is None:
                return None
            self._credentials.revoke(current.device_id)
            signals = self._forget(current.device_id)
        self._emit(signals)
        self._changed()
        return current.device_id

    # -- Internals -------------------------------------------------------------------------

    def _forget(self, device_id: str) -> list[PhoneSignal]:
        signals = self._hub.forget(device_id)
        conn = self._live.pop(device_id, None)
        if conn is not None:
            conn.hang_up(protocol.encode("bye", DESKTOP_MESSAGES, reason="unpaired"))
        return signals

    def _open_listener(self) -> None:
        if self._listener is not None or self._stopping.is_set():
            return
        try:
            family = socket.AF_INET6 if ":" in self._host else socket.AF_INET
            listener = socket.create_server((self._host, self.port), family=family, backlog=4)
        except OSError as exc:
            self.listen_error = type(exc).__name__
            raise ListenerError(type(exc).__name__) from None
        self.listen_error = None
        listener.settimeout(POLL_SECONDS)
        self._listener = listener
        self.port = listener.getsockname()[1]
        self._spawn(self._accept_loop, "anki-bully-companion-accept", listener)
        self._logger.info("Phone companion: listening on the local network.")

    def _close_if_idle(self) -> None:
        if (
            self._hub.study_state != "studying"
            and not self._offers.live()
            and self._pairing == 0  # its offer is consumed, but it mustn't be cut off
        ):
            self._close_listener()

    def _close_listener(self) -> None:
        listener, self._listener = self._listener, None
        if listener is not None:
            # Linux keeps a listening socket accepting while another thread waits on it,
            # so close() alone could leave it open for a poll and make reopening the same
            # port fail (measured in 6B). shutdown() stops it at once; macOS refuses it on a
            # listening socket (ENOTCONN), where close() is already immediate.
            with contextlib.suppress(OSError):
                listener.shutdown(socket.SHUT_RDWR)
            listener.close()
            self._logger.info("Phone companion: stopped listening.")
        for conn in self._all:
            conn.hang_up()

    def _spawn(self, target: Callable[..., None], name: str, *args: object) -> None:
        thread = threading.Thread(target=target, args=args, name=name, daemon=True)
        self._threads = [t for t in self._threads if t.is_alive()]
        self._threads.append(thread)
        thread.start()

    def _throttled(self, now: float) -> bool:
        while self._failures and now - self._failures[0] > FAILURE_WINDOW_SECONDS:
            self._failures.popleft()
        return len(self._failures) >= MAX_FAILED_HANDSHAKES

    def _accept_loop(self, listener: socket.socket) -> None:
        while not self._stopping.is_set():
            try:
                sock, address = listener.accept()
            except TimeoutError:
                continue
            except OSError:
                return  # closed
            with self._lock:
                refuse = (
                    self._listener is not listener
                    or self._count >= MAX_CONNECTIONS
                    or (self._local_only and not is_local_peer(str(address[0])))
                    or self._throttled(time.monotonic())
                )
                if not refuse:
                    self._count += 1
            if refuse:
                with contextlib.suppress(OSError):
                    sock.close()
                continue
            self._spawn(self._serve, "anki-bully-companion-connection", sock)

    def _tick_loop(self) -> None:
        while not self._stopping.wait(1.0):
            with self._lock:
                signals = self._hub.tick()
                for device_id, frame in self._hub.due_renewals().items():
                    conn = self._live.get(device_id)
                    if conn is not None:
                        conn.post(frame)
                if self._listener is not None and not self._all:
                    self._close_if_idle()  # the pairing offer expired
            self._emit(signals)

    def _psk_for(self, identity: str) -> bytes | None:
        self._identity.value = identity
        with self._lock:
            if identity.startswith("p."):
                offer = self._offers.peek(identity)
                return tls_psk(offer.secret) if offer else None
            credential = self._credentials.get(identity)
            return tls_psk(credential.key) if credential else None

    def _serve(self, sock: socket.socket) -> None:
        """Owner thread of one connection, from handshake to close."""
        tls_sock: ssl.SSLSocket | None = None
        conn: _Connection | None = None
        try:
            sock.settimeout(HANDSHAKE_TIMEOUT_SECONDS)
            self._identity.value = None
            context = server_context(self._psk_for)  # fresh: nothing to resume
            try:
                tls_sock = context.wrap_socket(sock, server_side=True)
            except (OSError, ssl.SSLError):
                with self._lock:
                    self._failures.append(time.monotonic())
                raise
            identity: str | None = self._identity.value
            if identity is None:
                return  # no PSK lookup ran (a resumption): never guess who it is
            kind = "pairing" if identity.startswith("p.") else "device"
            cipher = tls_sock.cipher()
            self.last_connection = ConnectionInfo(
                kind, tls_sock.version() or "?", cipher[0] if cipher else "?"
            )
            tls_sock.settimeout(POLL_SECONDS)
            conn = _Connection(tls_sock)
            with self._lock:
                self._all.add(conn)
            if kind == "pairing":
                self._pair(conn, identity)
            else:
                self._device_session(conn, identity)
        except (OSError, ssl.SSLError, ProtocolError, _HungUpError) as exc:
            if not isinstance(exc, _HungUpError | TimeoutError):
                self._logger.debug("Phone companion connection closed (%s).", type(exc).__name__)
        except Exception as exc:  # a bug must close this connection, never the add-on
            self._logger.warning("Phone companion connection failed (%s).", type(exc).__name__)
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
            self._pairing += 1
        try:
            self._pair_with(conn, offer)
        finally:
            with self._lock:
                self._pairing -= 1
                self._close_if_idle()

    def _pair_with(self, conn: _Connection, offer: PairingOffer) -> None:
        offer_id = offer.offer_id
        message = next(self._messages(conn, CONFIRM_TIMEOUT_SECONDS), None)
        if message is None or message.type != "pair" or message["v"] != protocol.PROTOCOL_VERSION:
            return
        code = confirmation_code(offer.secret, offer_id, message["nonce"])
        if not self._confirm(code):
            self._logger.info("Phone companion: pairing not confirmed.")
            return
        credential = DeviceCredential.new()
        self._on_paired(credential)  # saved first: a failure means no pairing at all
        with self._lock:
            signals: list[PhoneSignal] = []
            for old in self._credentials.replace(credential):  # one phone per profile
                signals += self._forget(old)
        self._emit(signals)
        conn.sock.sendall(
            protocol.encode(
                "paired", DESKTOP_MESSAGES, device=credential.device_id, key=b64url(credential.key)
            )
        )
        self._logger.info("Phone companion: a phone was paired.")
        self._changed()

    def _device_session(self, conn: _Connection, device_id: str) -> None:
        with self._lock:
            old = self._live.get(device_id)
            if old is not None:
                old.hang_up(protocol.encode("bye", DESKTOP_MESSAGES, reason="replaced"))
            self._live[device_id] = conn
            self._hub.on_connect(device_id)
        self._changed()
        try:
            for message in self._messages(conn, self._read_timeout):
                with self._lock:
                    if self._live.get(device_id) is not conn:
                        continue  # replaced or revoked: the next flush says goodbye
                    outcome = self._hub.on_message(device_id, message)
                for frame in outcome.replies:
                    conn.post(frame)
                self._emit(outcome.signals)
                if outcome.unpaired:
                    self._on_unpaired(device_id)
                if message.type in ("hello", "status") or outcome.unpaired:
                    self._changed()
                if outcome.close:
                    conn.hang_up()
        finally:
            with self._lock:
                if self._live.get(device_id) is conn:
                    del self._live[device_id]
                    self._hub.on_disconnect(device_id)
            self._changed()

    def _emit(self, signals: list[PhoneSignal]) -> None:
        if not signals:
            return
        try:
            self._on_signals(signals)
        except Exception as exc:  # a consumer bug must never take the link down
            self._logger.warning("Phone companion signal handling failed (%s).", type(exc).__name__)

    def _changed(self) -> None:
        try:
            self._on_change()
        except Exception as exc:
            self._logger.warning("Phone companion status update failed (%s).", type(exc).__name__)
