"""A fake :class:`~anki_bully.integration.companion_link.CompanionLink` for tests.

It drives the real :class:`~anki_bully.core.companion_hub.CompanionHub` and
the service's callbacks synchronously from the test thread (standing in for
the link's threads), without sockets or TLS, so the service, controller and
add-on wiring are tested on every Python version. The real link is tested
end to end in :mod:`tests.test_companion_link` (Python 3.13).
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import Callable
from typing import Any, ClassVar

from anki_bully.core.companion_hub import CompanionHub, HubStatus, PhoneSignal
from anki_bully.core.companion_pairing import (
    CredentialStore,
    DeviceCredential,
    OfferBook,
    PairingOffer,
    confirmation_code,
)
from anki_bully.core.companion_protocol import Message
from anki_bully.integration.companion_link import ListenerError

LAN_ADDRESS = "192.168.1.20"


class FakeLink:
    instances: ClassVar[list[FakeLink]] = []
    fail_start: ClassVar[Exception | None] = None
    fail_listen: ClassVar[bool] = False

    def __init__(
        self,
        hub: CompanionHub,
        credentials: CredentialStore,
        offers: OfferBook,
        *,
        confirm: Callable[[str], bool],
        on_signals: Callable[[list[PhoneSignal]], None],
        on_paired: Callable[[DeviceCredential], None],
        on_unpaired: Callable[[str], None],
        on_change: Callable[[], None],
        logger: logging.Logger,
        host: str,
        port: int,
        clock: Callable[[], float] | None = None,
        **_: Any,
    ) -> None:
        self.hub = hub
        self.credentials = credentials
        self.offers = offers
        self.confirm = confirm
        self.on_signals = on_signals
        self.on_paired = on_paired
        self.on_unpaired = on_unpaired
        self.on_change = on_change
        self.host = host
        self.port = port
        self.listening = False
        self.started = False
        self.stopped = False
        self.device: str | None = None
        self.epoch = secrets.token_hex(16)
        self.seq = 0
        self.closed_connections = 0
        FakeLink.instances.append(self)

    # -- CompanionLink's interface -----------------------------------------------------------

    def start(self) -> None:
        if FakeLink.fail_start is not None:
            raise FakeLink.fail_start
        self.started = True

    def stop(self) -> None:
        self.stopped = True
        self._close()

    @property
    def threads_alive(self) -> int:
        return 0

    def status(self) -> HubStatus:
        return self.hub.status()

    def episode_started_at(self) -> float | None:
        return self.hub.episode_started_at()

    def begin_pairing(self) -> PairingOffer:
        self._open()
        return self.offers.create(self.host, self.port)

    def cancel_pairing(self) -> None:
        self.offers.discard()
        self._close_if_idle()

    def current_offer(self) -> PairingOffer | None:
        return self.offers.current()

    def set_study_state(self, state: str) -> None:
        if state == self.hub.study_state:
            return
        if state == "studying":
            self._open()
        self.hub.set_study_state(state)
        if state != "studying":
            self._drop()
            self._close_if_idle()
        self.on_change()

    def revoke(self) -> str | None:
        current = self.credentials.current
        if current is None:
            return None
        self.credentials.revoke(current.device_id)
        signals = self.hub.forget(current.device_id)
        if self.device == current.device_id:
            self._drop()
        if signals:
            self.on_signals(signals)
        return current.device_id

    # -- Simulated phone (runs "on the link thread", i.e. here) ------------------------------

    def pair(self) -> bool:
        """A phone scans the current offer; returns whether the desktop confirmed."""
        offer = self.offers.current()
        assert offer is not None, "no pairing offer is shown"
        if self.offers.consume(offer.offer_id) is None:
            return False
        code = confirmation_code(offer.secret, offer.offer_id, secrets.token_hex(16))
        try:
            if not self.confirm(code):
                return False
            credential = DeviceCredential.new()
            self.on_paired(credential)
            for old in self.credentials.replace(credential):
                self.hub.forget(old)
            self.on_change()
            return True
        finally:
            self._close_if_idle()  # as the real link does once pairing is over

    def connect(self, caps: tuple[str, ...] = ("phone_use", "cleared")) -> None:
        current = self.credentials.current
        assert current is not None, "pair first"
        assert self.listening, "the desktop isn't listening"
        self.device = current.device_id
        self.hub.on_connect(self.device)
        self.hub.on_message(
            self.device, Message("hello", {"v": 1, "epoch": self.epoch, "caps": list(caps)})
        )
        self.on_change()

    def send(self, kind: str, **fields: Any) -> None:
        assert self.device is not None, "connect first"
        self.seq += 1
        fields = {"seq": self.seq, **fields}
        if kind in ("distraction", "cleared", "usage"):
            fields.setdefault("age_ms", 0)
            fields.setdefault("session", self.session)
        outcome = self.hub.on_message(self.device, Message(kind, fields))
        if outcome.signals:
            self.on_signals(list(outcome.signals))
        if outcome.unpaired:
            self.on_unpaired(self.device)
        if outcome.close:
            self._drop()
        self.on_change()

    def tick(self) -> None:
        signals = self.hub.tick()
        if signals:
            self.on_signals(signals)

    @property
    def session(self) -> str | None:
        return self.hub._session

    # -- Internals ------------------------------------------------------------------------------

    def _open(self) -> None:
        if FakeLink.fail_listen:
            raise ListenerError("OSError")
        self.listening = True

    def _close_if_idle(self) -> None:
        if self.hub.study_state != "studying" and not self.offers.live():
            self._close()

    def _close(self) -> None:
        self.listening = False
        self._drop()

    def _drop(self) -> None:
        if self.device is not None:
            self.hub.on_disconnect(self.device)
            self.device = None
            self.closed_connections += 1
