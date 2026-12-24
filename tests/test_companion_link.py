"""The companion listener end to end, with simulated phones over real TLS-PSK on loopback.

These use real sockets and threads (the link's), so they wait by polling with
a deadline (``wait_until``) instead of a fake clock. TLS-PSK needs Python 3.13
(Anki 25.07+); elsewhere they skip, and :mod:`tests.test_companion_service`
covers the logic with a fake link.
"""

from __future__ import annotations

import contextlib
import logging
import socket
import ssl
import struct
import threading
import time
from collections.abc import Iterator

import pytest

from anki_bully.core.companion_hub import CompanionHub, Monitoring, PhoneSignal, SignalKind
from anki_bully.core.companion_pairing import CredentialStore, DeviceCredential, OfferBook
from anki_bully.integration.companion_link import (
    MAX_CONNECTIONS,
    CompanionLink,
    ListenerError,
    is_local_peer,
    self_test,
    tls_available,
)
from tests.companion_phone import (
    IPHONE_CAPS,
    SimulatedPhone,
    manual_ticket,
    parse_uri,
    wait_until,
)

pytestmark = pytest.mark.skipif(not tls_available(), reason="TLS-PSK needs Python 3.13+")

HOST = "127.0.0.1"


class Harness:
    def __init__(self, *, confirm: bool = True, port: int = 0) -> None:
        self.credentials = CredentialStore()
        self.offers = OfferBook(time.monotonic)
        self.hub = CompanionHub(time.monotonic, self.credentials)
        self.signals: list[PhoneSignal] = []
        self.paired: list[DeviceCredential] = []
        self.unpaired: list[str] = []
        self.codes: list[str] = []
        self.answer = confirm
        self.fail_save = False
        self.lock = threading.Lock()
        self.link = CompanionLink(
            self.hub,
            self.credentials,
            self.offers,
            confirm=self._confirm,
            on_signals=self._on_signals,
            on_paired=self._on_paired,
            on_unpaired=self.unpaired.append,
            on_change=lambda: None,
            logger=logging.getLogger("test.companion"),
            host=HOST,
            port=port,
        )
        self.link.start()
        self.phones: list[SimulatedPhone] = []

    def _confirm(self, code: str) -> bool:
        self.codes.append(code)
        return self.answer

    def _on_signals(self, signals: list[PhoneSignal]) -> None:
        with self.lock:
            self.signals.extend(signals)

    def _on_paired(self, credential: DeviceCredential) -> None:
        if self.fail_save:
            raise OSError("disk full")
        self.paired.append(credential)

    def kinds(self) -> list[SignalKind]:
        with self.lock:
            return [s.kind for s in self.signals]

    def phone(self, caps: tuple[str, ...] = ("phone_use", "cleared")) -> SimulatedPhone:
        phone = SimulatedPhone(caps)
        self.phones.append(phone)
        return phone

    def paired_phone(self, caps: tuple[str, ...] = ("phone_use", "cleared")) -> SimulatedPhone:
        phone = self.phone(caps)
        offer = self.link.begin_pairing()
        assert phone.pair(parse_uri(offer.to_uri()))
        return phone

    def close(self) -> None:
        for phone in self.phones:
            phone.close()
        self.link.stop()


@pytest.fixture
def harness() -> Iterator[Harness]:
    h = Harness()
    yield h
    h.close()
    assert h.link.threads_alive == 0


def _connectable(port: int) -> bool:
    try:
        with socket.create_connection((HOST, port), timeout=0.5):
            return True
    except OSError:
        return False


def _refused(phone: SimulatedPhone) -> bool:
    """The phone's key no longer opens a session."""
    try:
        phone.connect()
        phone.wait_for("welcome", timeout=2)
    except (ssl.SSLError, OSError, ConnectionError):
        return True
    return False


def _studying(harness: Harness, phone: SimulatedPhone) -> None:
    harness.link.set_study_state("studying")
    phone.connect()
    phone.wait_for("study", state="studying")


# -- Basics ---------------------------------------------------------------------------------


def test_the_self_test_negotiates_tls_with_a_psk() -> None:
    assert self_test() in ("TLSv1.2", "TLSv1.3")


def test_nothing_listens_until_pairing_or_studying(harness: Harness) -> None:
    assert not harness.link.listening
    harness.link.set_study_state("studying")
    assert harness.link.listening
    port = harness.link.port
    harness.link.set_study_state("idle")
    assert not harness.link.listening
    assert not _connectable(port)


def test_only_local_peers_are_accepted() -> None:
    for address in ("127.0.0.1", "192.168.1.5", "10.0.0.2", "172.16.4.4", "fe80::1", "::1"):
        assert is_local_peer(address), address
    for address in ("8.8.8.8", "1.1.1.1", "2001:4860::8888", "0.0.0.0", "not an ip"):
        assert not is_local_peer(address), address


# -- Pairing -------------------------------------------------------------------------------


def test_pairing_by_qr_code_with_confirmation(harness: Harness) -> None:
    offer = harness.link.begin_pairing()
    assert harness.link.listening
    phone = harness.phone()
    assert phone.pair(parse_uri(offer.to_uri()))
    assert harness.codes == [phone.shown_code]  # the desktop showed the phone's code
    assert len(harness.paired) == 1
    assert phone.credential == harness.paired[0]
    assert harness.credentials.current == phone.credential
    assert harness.link.last_connection is not None
    assert harness.link.last_connection.kind == "pairing"
    # The offer is single-use, and the listener closes once pairing is over.
    assert wait_until(lambda: not harness.link.listening)


def test_pairing_with_the_typed_code(harness: Harness) -> None:
    offer = harness.link.begin_pairing()
    phone = harness.phone()
    assert phone.pair(manual_ticket(offer.manual_code(), HOST, harness.link.port))
    assert phone.credential is not None


def test_a_declined_confirmation_pairs_nothing(harness: Harness) -> None:
    harness.answer = False
    offer = harness.link.begin_pairing()
    assert not harness.phone().pair(parse_uri(offer.to_uri()))
    assert harness.paired == []
    assert harness.credentials.current is None


def test_an_offer_works_only_once(harness: Harness) -> None:
    offer = harness.link.begin_pairing()
    ticket = parse_uri(offer.to_uri())
    assert harness.phone().pair(ticket)
    harness.link.set_study_state("studying")  # keep the listener open
    assert not harness.phone().pair(ticket)
    assert len(harness.paired) == 1


def test_a_wrong_or_expired_pairing_secret_fails_the_handshake(harness: Harness) -> None:
    offer = harness.link.begin_pairing()
    wrong = parse_uri(offer.to_uri())
    forged = type(wrong)(wrong.host, wrong.port, bytes(20))
    assert not harness.phone().pair(forged)
    assert harness.paired == []
    harness.link.cancel_pairing()
    assert not harness.link.listening


def test_a_failed_save_means_no_pairing(harness: Harness) -> None:
    harness.fail_save = True
    offer = harness.link.begin_pairing()
    assert not harness.phone().pair(parse_uri(offer.to_uri()))
    assert harness.credentials.current is None


def test_pairing_waiting_for_confirmation_survives_the_session_ending(harness: Harness) -> None:
    release = threading.Event()

    def slow_confirm(code: str) -> bool:
        harness.codes.append(code)
        return release.wait(5)

    harness.link._confirm = slow_confirm
    harness.link.set_study_state("studying")
    offer = harness.link.begin_pairing()
    phone = harness.phone()
    result: list[bool] = []
    thread = threading.Thread(target=lambda: result.append(phone.pair(parse_uri(offer.to_uri()))))
    thread.start()
    assert wait_until(lambda: harness.codes)
    harness.link.set_study_state("idle")  # the review session ended meanwhile
    assert harness.link.listening  # not cut off mid-confirmation
    release.set()
    thread.join(5)
    assert result == [True]
    assert wait_until(lambda: not harness.link.listening)


def test_pairing_a_new_phone_replaces_the_old_one(harness: Harness) -> None:
    first = harness.paired_phone()
    _studying(harness, first)
    second = harness.paired_phone()
    assert harness.credentials.current == second.credential
    assert first.wait_closed()
    first.drop_connection()
    assert _refused(first)


# -- Authenticated sessions -----------------------------------------------------------------


def test_an_android_episode_reaches_the_desktop(harness: Harness) -> None:
    phone = harness.paired_phone()
    _studying(harness, phone)
    assert harness.link.last_connection is not None
    assert harness.link.last_connection.kind == "device"
    assert harness.link.last_connection.cipher  # negotiated with forward secrecy (ECDHE/DHE)
    assert (
        "PSK" in harness.link.last_connection.cipher
        or harness.link.last_connection.version == "TLSv1.3"
    )
    phone.report_status("active")
    assert phone.pick_up()
    assert wait_until(lambda: SignalKind.PHONE_DISTRACTION in harness.kinds())
    assert phone.put_down()
    assert wait_until(lambda: SignalKind.PHONE_CLEARED in harness.kinds())
    assert harness.link.status().monitoring is Monitoring.ACTIVE
    assert wait_until(lambda: phone.unacked() == 0)


def test_iphone_thresholds_are_point_events_counted_once(harness: Harness) -> None:
    phone = harness.paired_phone(IPHONE_CAPS)
    _studying(harness, phone)
    for used in (10, 30, 30, 60):
        phone.usage(used)
    assert wait_until(lambda: harness.kinds().count(SignalKind.PHONE_USAGE_THRESHOLD) == 3)
    with harness.lock:
        used_values = [s.used_seconds for s in harness.signals if s.used_seconds is not None]
    assert used_values == [10, 30, 60]
    assert SignalKind.PHONE_CLEARED not in harness.kinds()


def test_replayed_and_wrong_session_events_are_ignored(harness: Harness) -> None:
    phone = harness.paired_phone()
    _studying(harness, phone)
    phone.report_status("active")
    phone.pick_up()
    assert wait_until(lambda: SignalKind.PHONE_DISTRACTION in harness.kinds())
    phone.put_down()
    assert wait_until(lambda: SignalKind.PHONE_CLEARED in harness.kinds())
    phone.resend(2)  # the old distraction frame again
    phone.send_event_for("0" * 32)  # a session that isn't this one
    phone.heartbeat()
    time.sleep(0.3)  # real threads: give a wrongly accepted event time to show up
    assert harness.kinds().count(SignalKind.PHONE_DISTRACTION) == 1


def test_a_new_session_rejects_the_previous_sessions_events(harness: Harness) -> None:
    phone = harness.paired_phone()
    _studying(harness, phone)
    old = phone.session
    assert old is not None
    harness.link.set_study_state("idle")
    assert phone.wait_closed()
    harness.link.set_study_state("studying")
    phone.connect()
    phone.wait_for("study", state="studying")
    assert phone.session != old
    phone.send_event_for(old)
    phone.heartbeat()
    time.sleep(0.3)
    assert SignalKind.PHONE_DISTRACTION not in harness.kinds()


def test_a_break_closes_the_listener_and_resumes_the_same_session(harness: Harness) -> None:
    phone = harness.paired_phone()
    _studying(harness, phone)
    session = phone.session
    harness.link.set_study_state("break")
    assert phone.wait_closed()
    assert not harness.link.listening
    harness.link.set_study_state("studying")
    phone.connect()
    assert phone.wait_for("study", state="studying")["session"] == session


def test_revoking_closes_the_live_connection_and_refuses_the_key(harness: Harness) -> None:
    phone = harness.paired_phone()
    _studying(harness, phone)
    revoked = harness.link.revoke()
    assert phone.credential is not None
    assert revoked == phone.credential.device_id
    assert phone.wait_closed()
    phone.drop_connection()
    assert _refused(phone)
    assert harness.link.status().paired is False


def test_the_phone_can_unpair_itself(harness: Harness) -> None:
    phone = harness.paired_phone()
    _studying(harness, phone)
    phone.unpair()
    assert wait_until(lambda: harness.unpaired)
    assert harness.credentials.current is None


def test_unavailable_monitoring_is_reported_never_as_focus(harness: Harness) -> None:
    phone = harness.paired_phone()
    _studying(harness, phone)
    phone.report_status("active")
    phone.pick_up()
    phone.report_status("unavailable", "permission_revoked")
    assert wait_until(lambda: SignalKind.MONITORING_UNAVAILABLE in harness.kinds())
    assert SignalKind.PHONE_CLEARED not in harness.kinds()
    status = harness.link.status()
    assert status.monitoring is Monitoring.UNAVAILABLE
    assert status.reason == "permission_revoked"


# -- Hostile traffic -------------------------------------------------------------------------


def test_garbage_before_the_handshake_is_dropped(harness: Harness) -> None:
    harness.link.set_study_state("studying")
    with socket.create_connection((HOST, harness.link.port), timeout=2) as raw:
        raw.sendall(b"GET / HTTP/1.1\r\nHost: x\r\n\r\n")
        raw.settimeout(6)
        try:
            data = raw.recv(100)
        except OSError:
            data = b""
        assert not data.startswith(b"HTTP")


def test_an_oversized_or_malformed_frame_closes_the_connection(harness: Harness) -> None:
    phone = harness.paired_phone()
    _studying(harness, phone)
    phone.send_raw(struct.pack(">H", 4000) + b"x" * 4000)
    assert phone.wait_closed()
    phone.drop_connection()
    phone.connect()
    phone.wait_for("study", state="studying")
    phone.send_raw(struct.pack(">H", 5) + b"nope!")
    assert phone.wait_closed()


def test_flooding_closes_the_connection(harness: Harness) -> None:
    phone = harness.paired_phone()
    _studying(harness, phone)
    for _ in range(60):
        phone.heartbeat()
    assert phone.wait_closed()


def test_connection_count_is_bounded(harness: Harness) -> None:
    harness.link.set_study_state("studying")
    held: list[socket.socket] = []
    try:
        for _ in range(MAX_CONNECTIONS):
            held.append(socket.create_connection((HOST, harness.link.port), timeout=2))
        assert wait_until(lambda: harness.link._count == MAX_CONNECTIONS)
        extra = socket.create_connection((HOST, harness.link.port), timeout=2)
        extra.settimeout(2)
        with contextlib.suppress(OSError):
            assert extra.recv(1) == b""  # refused: closed at once
        extra.close()
    finally:
        for sock in held:
            sock.close()


# -- Lifecycle -------------------------------------------------------------------------------


def test_stop_closes_everything_and_the_port_is_free_again() -> None:
    harness = Harness()
    phone = harness.paired_phone()
    _studying(harness, phone)
    port = harness.link.port
    harness.close()
    assert harness.link.threads_alive == 0
    assert not _connectable(port)
    again = Harness(port=port)  # immediate reuse of the same port
    try:
        again.link.set_study_state("studying")
        assert again.link.port == port
    finally:
        again.close()


def test_a_taken_port_is_a_listener_error() -> None:
    blocker = socket.create_server((HOST, 0))
    try:
        harness = Harness(port=blocker.getsockname()[1])
        try:
            with pytest.raises(ListenerError):
                harness.link.set_study_state("studying")
            assert not harness.link.listening
        finally:
            harness.close()
    finally:
        blocker.close()
