"""Desktop server and simulated phone over real loopback TLS.

Synchronisation uses queues with timeouts; the only polling waits for the
server's 1 s timer to close the listener after pairing. Heartbeat expiry and
lease renewal are covered deterministically in test_hub.py.
"""

import contextlib
import json
import queue
import socket
import ssl
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from companion_link import tls
from companion_link.hub import CompanionHub, PhoneSignal, SignalKind
from companion_link.pairing import CredentialStore, OfferBook, tls_psk
from companion_link.phone_sim import SimulatedPhone
from companion_link.server import ConnectionInfo, DesktopServer, ListenerError, is_local_peer

pytestmark = pytest.mark.skipif(
    not getattr(ssl, "HAS_PSK", False) or not hasattr(ssl.SSLContext, "set_psk_server_callback"),
    reason="ssl PSK callbacks need Python 3.13+ (the version Anki bundles)",
)


class Desktop:
    def __init__(self, accept: bool = True) -> None:
        self.phones: list[SimulatedPhone] = []
        self.signals: queue.Queue[PhoneSignal] = queue.Queue()
        self.connections: queue.Queue[ConnectionInfo] = queue.Queue()
        self.codes: list[str] = []
        self.accept = accept
        self.credentials = CredentialStore()
        self.hub = CompanionHub(time.monotonic, self.credentials)
        self.server = DesktopServer(
            self.hub, self.credentials, OfferBook(), confirm=self._confirm,
            on_signal=self.signals.put, on_connection=self.connections.put,
        )  # fmt: skip
        self.server.start()

    def _confirm(self, code: str) -> bool:
        self.codes.append(code)
        return self.accept

    def next_signal(self, timeout: float = 5.0) -> PhoneSignal:
        return self.signals.get(timeout=timeout)

    def no_signal(self) -> bool:
        return self.signals.empty()

    def phone(
        self,
        caps: tuple[str, ...] = ("phone_use", "cleared"),
        clock: Callable[[], float] = time.monotonic,
    ) -> SimulatedPhone:
        phone = SimulatedPhone(caps, clock)
        self.phones.append(phone)
        return phone

    def close(self) -> None:
        for phone in self.phones:
            phone.close()
        self.server.stop()


@pytest.fixture
def desktop() -> Iterator[Desktop]:
    d = Desktop()
    yield d
    d.close()


def paired_phone(
    desktop: Desktop,
    caps: tuple[str, ...] = ("phone_use", "cleared"),
    clock: Callable[[], float] = time.monotonic,
) -> SimulatedPhone:
    """Pair, then start studying (the listener is closed otherwise) and connect."""
    phone = desktop.phone(caps, clock)
    shown: list[str] = []
    assert phone.pair(desktop.server.begin_pairing().to_uri(), shown.append)
    assert shown == desktop.codes  # the user compared the same code on both screens
    desktop.server.set_study_state("studying")
    phone.connect()
    phone.wait_for("welcome")
    phone.wait_for("study", state="studying")
    return phone


def roundtrip(phone: SimulatedPhone) -> None:
    """Wait until the desktop has processed everything sent so far."""
    phone.report_status("active")
    phone.wait_for("ack")


def test_pair_study_and_detect(desktop: Desktop) -> None:
    phone = desktop.phone()
    assert phone.pair(desktop.server.begin_pairing().to_uri(), lambda code: None)
    assert len(desktop.credentials) == 1
    assert not phone.pick_up()  # not studying: the phone doesn't monitor at all
    desktop.server.set_study_state("studying")
    phone.connect()
    phone.wait_for("study", state="studying")
    phone.report_status("active")
    assert desktop.next_signal().kind is SignalKind.MONITORING_ACTIVE
    assert phone.pick_up()
    assert desktop.next_signal().kind is SignalKind.PHONE_DISTRACTION
    assert phone.put_down()
    assert desktop.next_signal().kind is SignalKind.PHONE_CLEARED
    phone.drop_connection()


def test_declined_pairing_stores_nothing() -> None:
    d = Desktop(accept=False)
    try:
        phone = d.phone()
        assert not phone.pair(d.server.begin_pairing().to_uri(), lambda code: None)
        assert len(d.credentials) == 0
        assert phone.credential is None
    finally:
        d.close()


def test_a_used_offer_cannot_pair_a_second_phone(desktop: Desktop) -> None:
    uri = desktop.server.begin_pairing().to_uri()
    assert desktop.phone().pair(uri, lambda c: None)
    with pytest.raises(ssl.SSLError):
        desktop.phone().pair(uri, lambda c: None)
    assert len(desktop.credentials) == 1


def test_resent_events_after_a_dropped_connection_count_once(desktop: Desktop) -> None:
    phone = paired_phone(desktop)
    roundtrip(phone)
    desktop.next_signal()  # monitoring active
    phone.drop_connection()
    assert phone.pick_up()  # offline: queued
    assert phone.unacked() == 1
    phone.connect()
    phone.wait_for("ack")
    assert desktop.next_signal().kind is SignalKind.PHONE_DISTRACTION
    phone.drop_connection()
    phone.connect()  # nothing left to resend
    roundtrip(phone)
    assert desktop.no_signal()


def test_revoked_phones_cannot_connect(desktop: Desktop) -> None:
    phone = paired_phone(desktop)
    assert phone.credential is not None
    desktop.server.revoke(phone.credential.device_id)
    with pytest.raises(ConnectionError):
        phone.wait_for("never")  # the live connection was closed
    with pytest.raises(ssl.SSLError):
        phone.connect()  # the desktop no longer knows the key


def test_pairing_a_new_phone_replaces_the_old_one(desktop: Desktop) -> None:
    old = paired_phone(desktop)
    assert old.credential is not None
    new = desktop.phone()
    assert new.pair(desktop.server.begin_pairing().to_uri(), lambda code: None)
    assert desktop.credentials.ids() == [new.credential.device_id if new.credential else ""]
    assert old.wait_for("bye")["reason"] == "unpaired"  # its live connection was closed
    with pytest.raises(ssl.SSLError):
        old.connect()


def test_pairing_with_a_typed_code(desktop: Desktop) -> None:
    offer = desktop.server.begin_pairing()
    phone = desktop.phone()
    shown: list[str] = []
    assert phone.pair_manually(offer.manual_code(), "127.0.0.1", offer.port, shown.append)
    assert shown == desktop.codes
    assert len(desktop.credentials) == 1


def test_a_mistyped_code_fails_the_handshake(desktop: Desktop) -> None:
    offer = desktop.server.begin_pairing()
    code = offer.manual_code()
    typo = ("B" if code[0] != "B" else "C") + code[1:]
    with pytest.raises(ssl.SSLError):
        desktop.phone().pair_manually(typo, "127.0.0.1", offer.port, lambda code: None)
    assert len(desktop.credentials) == 0
    assert desktop.server.listening  # the real offer is still usable


def test_unpairing_from_the_phone(desktop: Desktop) -> None:
    phone = paired_phone(desktop)
    phone.unpair()
    assert phone.wait_for("bye")["reason"] == "unpaired"
    assert len(desktop.credentials) == 0


def test_the_listener_opens_only_for_pairing_or_study(desktop: Desktop) -> None:
    assert not desktop.server.listening  # started, but nothing listens
    phone = desktop.phone()
    assert phone.pair(desktop.server.begin_pairing().to_uri(), lambda code: None)
    port = desktop.server.port
    wait_until(lambda: not desktop.server.listening)  # the pairing window is over
    with pytest.raises(ConnectionRefusedError):
        phone.connect()
    desktop.server.set_study_state("studying")
    assert desktop.server.listening
    assert desktop.server.port == port  # same port, so the phone finds it again
    phone.connect()
    phone.wait_for("study", state="studying")
    desktop.server.set_study_state("break")
    assert phone.wait_for("study")["state"] == "break"
    assert phone.wait_for("bye")["reason"] == "session_end"
    assert not desktop.server.listening
    with pytest.raises(ConnectionRefusedError):
        phone.connect()
    desktop.server.set_study_state("studying")
    phone.connect()
    phone.wait_for("study", state="studying")
    desktop.server.set_study_state("idle")
    assert phone.wait_for("study")["state"] == "idle"
    assert not desktop.server.listening


@pytest.mark.parametrize("round_", range(5))
def test_a_closed_listener_stops_listening_at_once(desktop: Desktop, round_: int) -> None:
    """Linux kept a closed listener accepting until its next poll (found in 6B)."""
    desktop.server.set_study_state("studying")
    port = desktop.server.port
    time.sleep(0.05 * round_)  # catch the accept loop at different points of its poll
    desktop.server.set_study_state("break")
    # Refused, not merely slow: Windows retries a refused connect for about 2 s before
    # reporting it, so the timeout is longer than that (measured on Windows CI, 6B.1).
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection(("127.0.0.1", port), timeout=10).close()
    desktop.server.set_study_state("studying")  # reopening the same port works at once
    assert desktop.server.port == port


def test_a_port_in_use_is_reported_not_raised_as_oserror() -> None:
    with socket.create_server(("127.0.0.1", 0)) as taken:
        credentials = CredentialStore()
        server = DesktopServer(
            CompanionHub(time.monotonic, credentials), credentials, OfferBook(),
            confirm=lambda code: True, on_signal=lambda s: None,
            port=taken.getsockname()[1],
        )  # fmt: skip
        server.start()
        try:
            with pytest.raises(ListenerError):
                server.begin_pairing()
            assert not server.listening
        finally:
            server.stop()


def test_the_lease_ends_monitoring_when_the_desktop_goes_quiet(desktop: Desktop) -> None:
    now = [0.0]
    phone = paired_phone(desktop, clock=lambda: now[0])
    assert phone.monitoring_allowed()
    now[0] += 44
    assert phone.pick_up()
    now[0] += 2  # 46 s without a renewal: the desktop may be gone
    assert not phone.monitoring_allowed()
    assert not phone.put_down()


def test_screen_off_is_reported_as_dormant(desktop: Desktop) -> None:
    phone = paired_phone(desktop)
    phone.report_status("active")
    assert desktop.next_signal().kind is SignalKind.MONITORING_ACTIVE
    assert phone.pick_up()
    assert desktop.next_signal().kind is SignalKind.PHONE_DISTRACTION
    phone.screen_off()
    cleared = desktop.next_signal()
    assert (cleared.kind, cleared.reason) == (SignalKind.PHONE_CLEARED, "screen_off")
    assert desktop.next_signal().kind is SignalKind.MONITORING_DORMANT
    phone.screen_on()
    assert desktop.next_signal().kind is SignalKind.MONITORING_ACTIVE


def test_handshakes_are_reported_with_tls_details(desktop: Desktop) -> None:
    paired_phone(desktop)
    pairing, device = desktop.connections.get(timeout=5), desktop.connections.get(timeout=5)
    assert (pairing.kind, device.kind) == ("pairing", "device")
    for info in (pairing, device):
        assert info.version == "TLSv1.3"  # Python's client offers TLS 1.3 psk_dhe_ke
        assert not info.peer_is_ipv6


@pytest.mark.parametrize(
    ("address", "local"),
    [
        ("127.0.0.1", True),
        ("::1", True),
        ("192.168.1.20", True),
        ("10.0.0.5", True),
        ("172.16.4.4", True),
        ("169.254.10.10", True),
        ("fe80::1%en0", True),
        ("fd12:3456::1", True),
        ("::ffff:192.168.1.20", True),
        ("8.8.8.8", False),
        ("2001:4860::8888", False),
        ("::ffff:8.8.8.8", False),
        ("100.64.0.1", False),  # carrier-grade NAT: shared, not the user's own network
        ("0.0.0.0", False),
        ("not an address", False),
    ],
)
def test_only_local_peers_are_accepted(address: str, local: bool) -> None:
    assert is_local_peer(address) is local


def test_a_new_connection_replaces_the_old_one(desktop: Desktop) -> None:
    phone = paired_phone(desktop)
    first = phone.received
    phone.connect()
    phone.wait_for("welcome")
    msgs = []
    while (m := first.get(timeout=5)) is not None:
        msgs.append(m.type)
    assert "bye" in msgs


def wait_until(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    """Poll a condition the server's 1 s timer will make true (no fixed sleeps)."""
    deadline = time.monotonic() + timeout
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.05)


def frame(body: bytes) -> bytes:
    return len(body).to_bytes(2, "big") + body


def read_until_closed(sock: socket.socket) -> bytes:
    """Read to EOF; a desktop that doesn't hang up makes this raise TimeoutError."""
    sock.settimeout(5)
    data = b""
    try:
        while chunk := sock.recv(4096):
            data += chunk
    except (ConnectionResetError, ssl.SSLError):
        pass  # hung up abruptly: also closed
    return data


def device_socket(desktop: Desktop, phone: SimulatedPhone) -> ssl.SSLSocket:
    assert phone.credential is not None
    ctx = tls.client_context(phone.credential.device_id, tls_psk(phone.credential.key))
    raw = socket.create_connection(("127.0.0.1", desktop.server.port), timeout=5)
    return ctx.wrap_socket(raw, server_hostname=tls.SERVER_NAME)


def test_malformed_frames_close_the_connection(desktop: Desktop) -> None:
    phone = paired_phone(desktop)
    with device_socket(desktop, phone) as s:
        s.sendall(frame(b"hello"))  # not JSON
        assert read_until_closed(s) == b""


def test_floods_close_the_connection(desktop: Desktop) -> None:
    phone = paired_phone(desktop)
    hello = b'{"t":"hello","v":1,"epoch":"' + b"c" * 32 + b'","caps":[]}'
    with device_socket(desktop, phone) as s:
        with contextlib.suppress(OSError):  # it may have hung up already
            s.sendall(frame(hello) + frame(b'{"t":"hb"}') * 200)
        read_until_closed(s)
    assert len(desktop.credentials) == 1  # nothing else changed


def test_unauthenticated_connections_never_reach_the_protocol(desktop: Desktop) -> None:
    desktop.server.set_study_state("studying")
    with socket.create_connection(("127.0.0.1", desktop.server.port), timeout=5) as raw:
        raw.sendall(frame(b'{"t":"hb"}'))  # plain text, no TLS
        read_until_closed(raw)
    assert desktop.no_signal()


def test_a_resumed_tls_session_still_identifies_the_phone(desktop: Desktop) -> None:
    """Apple's TLS 1.2 client resumes earlier sessions (seen in the 6B macOS spike).

    A resumed handshake skips the PSK callback, so the desktop couldn't tell
    which phone it is. Every connection must therefore be a full handshake.
    """
    phone = paired_phone(desktop)
    assert phone.credential is not None
    ctx = tls.client_context(phone.credential.device_id, tls_psk(phone.credential.key))
    base: Any = tls.stdlib_context_class().__mro__[1]  # C-level setter: see test_tls.set_version
    base.maximum_version.__set__(ctx, ssl.TLSVersion.TLSv1_2)
    ctx.set_ciphers(tls.TLS12_CIPHERS)
    hello = b'{"t":"hello","v":1,"epoch":"' + b"e" * 32 + b'","caps":["phone_use"]}'

    def welcome(s: ssl.SSLSocket) -> bytes:
        s.sendall(frame(hello))
        return s.recv(4096)

    raw = socket.create_connection(("127.0.0.1", desktop.server.port), timeout=5)
    with ctx.wrap_socket(raw, server_hostname=tls.SERVER_NAME) as first:
        assert b'"welcome"' in welcome(first)
        session = first.session
    raw = socket.create_connection(("127.0.0.1", desktop.server.port), timeout=5)
    with ctx.wrap_socket(raw, server_hostname=tls.SERVER_NAME, session=session) as second:
        assert not second.session_reused  # TLS 1.2: a full handshake, the key proves who it is
        assert b'"welcome"' in welcome(second)


def test_an_iphone_extension_reports_thresholds_over_short_connections(desktop: Desktop) -> None:
    """The iOS monitor extension: connect, hello, read the study state, report, hang up."""
    phone = paired_phone(desktop)  # pairs, starts studying, connects (then closed below)
    phone.close()
    epoch = "f" * 32

    def report(seq: int, used_s: int, session: str | None = None) -> dict[str, object]:
        with device_socket(desktop, phone) as s:
            s.sendall(frame(json.dumps({"t": "hello", "v": 1, "epoch": epoch,
                                        "caps": ["usage_threshold"]}).encode()))  # fmt: skip
            replies = read_frames(s, 2)
            study = replies[1]
            assert study["t"] == "study"
            assert study["state"] == "studying"
            body = {"t": "usage", "seq": seq, "age_ms": 0, "session": session or study["session"],
                    "used_s": used_s}  # fmt: skip
            s.sendall(frame(json.dumps(body).encode()))
            return read_frames(s, 1)[0]

    assert report(1, 10) == {"t": "ack", "seq": 1}
    signal = desktop.next_signal()
    assert (signal.kind, signal.used_seconds) == (SignalKind.PHONE_USAGE_THRESHOLD, 10)
    assert report(2, 10) == {"t": "ack", "seq": 2}  # the same threshold again: ignored
    assert report(2, 30) == {"t": "ack", "seq": 2}  # a replayed number: ignored
    assert report(3, 30, session="0" * 32) == {"t": "ack", "seq": 3}  # wrong session: ignored
    with pytest.raises(queue.Empty):
        desktop.next_signal(timeout=0.5)
    assert report(4, 60) == {"t": "ack", "seq": 4}
    assert desktop.next_signal().used_seconds == 60


def read_frames(sock: ssl.SSLSocket, count: int) -> list[dict[str, Any]]:
    data = b""
    frames: list[dict[str, Any]] = []
    while len(frames) < count:
        chunk = sock.recv(4096)
        assert chunk, "closed"
        data += chunk
        while len(data) >= 2 and len(data) >= 2 + int.from_bytes(data[:2], "big"):
            length = int.from_bytes(data[:2], "big")
            frames.append(json.loads(data[2 : 2 + length]))
            data = data[2 + length :]
    return frames
