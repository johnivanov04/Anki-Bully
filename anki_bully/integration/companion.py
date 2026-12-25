"""The phone companion inside Anki: lifecycle, pairing, and phone events into review.

:class:`CompanionService` owns one profile's companion. :mod:`.addon` creates
it only while the feature is on, Anki Bully is enabled and a profile is
open, and stops it on profile close, when either is turned off, before an
add-on update, on removal and in ``teardown()``. When it doesn't exist,
nothing about the companion runs: no thread, no socket.

What it does:

- **Credential.** Loads the paired phone's key from the profile's file
  (:func:`~..core.storage.read_companion_credential`) and saves a new one
  when pairing completes, before the phone is told it's paired. Unpairing
  closes the connection and deletes the file.
- **Study state.** Follows the review session (through the controller's
  observer, :mod:`.addon`'s ``_Router``): ``studying`` while reviewing,
  ``break`` on a break, ``idle`` otherwise. A session that ends only because
  settings were saved is held for the reinstall, so the phone keeps the same
  session token and its later reports still count.
- **Signals.** The link reports validated phone signals on its threads.
  They're queued (bounded) with the study generation they arrived in and
  handled on Anki's main thread; anything from an earlier generation (the
  session ended or a break began meanwhile) is dropped, so a late event can
  never act in a later session.
- **Pairing confirmation.** The link waits (at most
  :data:`~.companion_link.CONFIRM_TIMEOUT_SECONDS`) while the pairing window
  shows the 6-digit code; closing the window answers "no".

Everything is non-fatal: failures are logged by exception type and shown
as a status line, never raised into review.
"""

from __future__ import annotations

import contextlib
import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from ..core.common import Clock
from ..core.companion_hub import (
    CompanionHub,
    HubStatus,
    Monitoring,
    PhoneSignal,
    Platform,
    SignalKind,
)
from ..core.companion_pairing import CredentialStore, DeviceCredential, OfferBook, PairingOffer
from ..core.session import EndReason
from ..core.storage import (
    StorageError,
    delete_companion_credential,
    read_companion_credential,
    write_companion_credential,
)
from .companion_link import (
    CONFIRM_TIMEOUT_SECONDS,
    CompanionLink,
    ListenerError,
    TlsUnavailableError,
    local_address,
)

MAX_QUEUED_SIGNALS = 64
"""Far more than a phone can send between two main-thread turns (20 frames/s at most)."""


class PhoneEvents(Protocol):
    """What the review session controller accepts from the companion (main thread)."""

    def phone_distraction(self, started_at: float, *, continued: bool = False) -> None: ...

    def phone_episode_ended(self) -> None: ...

    def phone_usage(self, used_seconds: int) -> None: ...

    def set_phone_monitored(self, monitored: bool) -> None: ...


class LinkLike(Protocol):
    """What the service uses of :class:`~.companion_link.CompanionLink` (tests use a fake)."""

    port: int

    def start(self) -> None: ...
    def stop(self) -> None: ...
    @property
    def listening(self) -> bool: ...
    @property
    def threads_alive(self) -> int: ...
    def status(self) -> HubStatus: ...
    def episode_started_at(self) -> float | None: ...
    def begin_pairing(self) -> PairingOffer: ...
    def cancel_pairing(self) -> None: ...
    def current_offer(self) -> PairingOffer | None: ...
    def set_study_state(self, state: str) -> None: ...
    def revoke(self) -> str | None: ...


class PairingState(StrEnum):
    NONE = "none"
    WAITING = "waiting"
    """An offer is shown; no phone has connected yet."""
    CONFIRM = "confirm"
    """A phone connected with the offer: compare the codes."""
    PAIRED = "paired"
    FAILED = "failed"
    EXPIRED = "expired"


class CompanionError(Exception):
    """Something the user asked for couldn't be done; the message is fixed text."""


@dataclass(frozen=True)
class CompanionStatus:
    """What the settings and pairing windows show (all fixed words; no identifiers)."""

    running: bool
    problem: str | None
    paired: bool
    connected: bool
    platform: Platform | None
    monitoring: Monitoring
    reason: str | None
    listening: bool
    address: str | None
    """Host and port the phone connects to, while known."""
    pairing: PairingState
    code: str | None
    """The 6-digit confirmation code while ``pairing`` is ``CONFIRM``."""
    offer: PairingOffer | None
    offer_remaining: float = 0.0


class CompanionService:
    def __init__(
        self,
        *,
        folder: Callable[[bool], Path | None],
        port: int,
        clock: Clock,
        logger: logging.Logger,
        post_to_main: Callable[[Callable[[], None]], None],
        events: Callable[[], PhoneEvents | None],
        link_factory: Callable[..., LinkLike] = CompanionLink,
        address_finder: Callable[[], str | None] = local_address,
    ) -> None:
        self._folder = folder
        self._port = port
        self._clock = clock
        self._logger = logger
        self._post = post_to_main
        self._events = events
        self._link_factory = link_factory
        self._address_finder = address_finder
        self._credentials = CredentialStore()
        self._offers = OfferBook(clock)
        self._hub = CompanionHub(clock, self._credentials)
        self._link: LinkLike | None = None
        self._lock = threading.Lock()  # guards the queue, the pairing prompt and the state
        self._queue: deque[tuple[int, PhoneSignal]] = deque()
        self._drain_pending = False
        self._dropped = 0
        self._generation = 0
        self._study = "idle"
        self._held = False
        self._held_state: str | None = None
        self._monitored = False
        self._running = False
        self._problem: str | None = None
        self._pairing = PairingState.NONE
        self._code: str | None = None
        self._answer: threading.Event | None = None
        self._answered_yes = False
        self._offer: PairingOffer | None = None

    # -- Lifecycle (main thread) -----------------------------------------------------------

    @property
    def port(self) -> int:
        return self._port

    def start(self) -> None:
        """Load the pairing and get ready; listens only once pairing or studying begins."""
        self._running = True
        self._load_credential()
        self._ensure_link()

    def stop(self) -> None:
        """Stop listening, close connections, cancel a pairing. Safe to call repeatedly."""
        self._running = False
        self._answer_prompt(False)
        link, self._link = self._link, None
        if link is not None:
            link.stop()
        with self._lock:
            self._queue.clear()
            self._generation += 1
            if self._pairing in (PairingState.WAITING, PairingState.CONFIRM):
                self._pairing = PairingState.NONE
            self._offer = None
        self._offers.discard()
        self._study = "idle"
        self._held = False
        self._set_monitored(False)

    @property
    def running(self) -> bool:
        return self._running

    def threads_alive(self) -> int:
        link = self._link
        return 0 if link is None else link.threads_alive

    # -- Study state (from the controller's observer, main thread) -------------------------

    def session_started(self, *, on_break: bool) -> None:
        self._set_study("break" if on_break else "studying")

    def observe(self, *, on_break: bool) -> None:
        if self._study != "idle" or self._held:
            self._set_study("break" if on_break else "studying")

    def session_ended(self, reason: EndReason) -> None:
        if reason is EndReason.RECONFIGURED and self._held:
            self._held_state = "idle"  # unless the reinstalled tracker resumes
            return
        self._set_study("idle")

    def begin_reconfigure(self) -> None:
        """Settings are being applied: a session end now may be followed by a resume."""
        self._held = True
        self._held_state = None

    def end_reconfigure(self) -> None:
        """Reinstall done: apply a session end that wasn't followed by a resume, or
        hand an Android episode still in progress to the new tracker."""
        held, self._held = self._held, False
        state, self._held_state = self._held_state, None
        if not held:
            return
        if state == "idle":
            self._set_study("idle")
            return
        if self._study == "studying":
            started = self._link.episode_started_at() if self._link is not None else None
            events = self._events()
            if events is not None:
                if started is not None:
                    events.phone_distraction(started, continued=True)
                events.set_phone_monitored(self._monitored)

    def _set_study(self, state: str) -> None:
        if self._held and state != "idle":
            self._held_state = None  # resumed: the same session continues
        if state == self._study:
            return
        self._study = state
        with self._lock:
            self._generation += 1  # nothing queued for the old state may act now
            self._queue.clear()
        if state != "studying":
            self._set_monitored(False)
        if state == "studying":
            self._ensure_link()
        link = self._link
        if link is None:
            self._hub.set_study_state(state)  # keeps the token logic (no phone can connect)
            return
        try:
            link.set_study_state(state)
        except ListenerError as exc:
            self._problem = _listen_problem(str(exc))
            # ListenerError's message is the OSError's type name, never an address
            self._logger.warning("Phone companion couldn't listen (%s).", exc)

    # -- Pairing (main thread) ---------------------------------------------------------------

    def begin_pairing(self) -> PairingOffer:
        """Show a new single-use offer; raises :class:`CompanionError` with a reason."""
        link = self._ensure_link()
        if link is None:
            raise CompanionError(self._problem or "The phone companion isn't available.")
        try:
            offer = link.begin_pairing()
        except ListenerError as exc:
            self._problem = _listen_problem(str(exc))
            raise CompanionError(self._problem) from None
        with self._lock:
            self._pairing = PairingState.WAITING
            self._offer = offer
        self._logger.info("Phone companion: pairing started.")
        return offer

    def cancel_pairing(self) -> None:
        self._answer_prompt(False)
        if self._link is not None:
            self._link.cancel_pairing()
        with self._lock:
            if self._pairing in (PairingState.WAITING, PairingState.CONFIRM):
                self._pairing = PairingState.NONE
            self._offer = None

    def answer_confirmation(self, codes_match: bool) -> None:
        self._answer_prompt(codes_match)

    def unpair(self) -> None:
        """Forget the phone now (closing its connection) and delete its key from disk."""
        link = self._link
        if link is not None:
            link.revoke()
        else:
            current = self._credentials.current
            if current is not None:
                self._credentials.revoke(current.device_id)
        self._set_monitored(False)
        events = self._events()
        if events is not None:
            events.phone_episode_ended()
        self._delete_credential()
        with self._lock:
            if self._pairing is PairingState.PAIRED:
                self._pairing = PairingState.NONE
        self._logger.info("Phone companion: phone unpaired.")

    # -- Status (main thread) -------------------------------------------------------------------

    def status(self) -> CompanionStatus:
        link = self._link
        hub: HubStatus = link.status() if link is not None else self._hub.status()
        now = self._clock()
        with self._lock:
            pairing = self._pairing
            offer = self._offer if pairing is PairingState.WAITING else None
            if offer is not None and offer.expired(now):
                # Used offers move on to CONFIRM; only an unused one expires.
                pairing = self._pairing = PairingState.EXPIRED
                offer = self._offer = None
            code = self._code if pairing is PairingState.CONFIRM else None
        address = None
        if link is not None:
            host = offer.address if offer is not None else None
            address = host or _address(self._host or "", link.port)
        return CompanionStatus(
            running=self._running,
            problem=self._problem,
            paired=hub.paired,
            connected=hub.connected,
            platform=hub.platform,
            monitoring=hub.monitoring,
            reason=hub.reason,
            listening=link is not None and link.listening,
            address=address,
            pairing=pairing,
            code=code,
            offer=offer,
            offer_remaining=offer.remaining(now) if offer is not None else 0.0,
        )

    # -- Link callbacks (link threads) ------------------------------------------------------

    def _confirm(self, code: str) -> bool:
        answer = threading.Event()
        with self._lock:
            if not self._running or self._pairing is not PairingState.WAITING:
                return False
            self._answer = answer
            self._answered_yes = False
            self._code = code
            self._pairing = PairingState.CONFIRM
            self._offer = None
        answered = answer.wait(CONFIRM_TIMEOUT_SECONDS)
        with self._lock:
            confirmed = answered and self._answered_yes and self._running
            self._answer = None
            self._code = None
            if not confirmed:
                self._pairing = PairingState.FAILED
        return confirmed

    def _answer_prompt(self, yes: bool) -> None:
        with self._lock:
            answer = self._answer
            self._answered_yes = yes
        if answer is not None:
            answer.set()

    def _paired(self, credential: DeviceCredential) -> None:
        """Save before the phone hears it's paired; a failure aborts the pairing."""
        try:
            folder = self._folder(True)
            if folder is None:
                raise StorageError("no profile folder")
            write_companion_credential(folder, credential.to_record())
        except StorageError:
            with self._lock:
                self._pairing = PairingState.FAILED
            self._logger.warning("Phone companion: couldn't save the pairing.")
            raise
        with self._lock:
            self._pairing = PairingState.PAIRED

    def _unpaired(self, _device_id: str) -> None:
        self._post(self._delete_credential)

    def _signals(self, signals: list[PhoneSignal]) -> None:
        with self._lock:
            generation = self._generation
            for signal in signals:
                if len(self._queue) >= MAX_QUEUED_SIGNALS:
                    self._dropped += 1
                    continue
                self._queue.append((generation, signal))
            schedule = not self._drain_pending
            self._drain_pending = True
        if schedule:
            self._post(self._drain)

    def _changed(self) -> None:
        with self._lock:
            schedule = not self._drain_pending
            self._drain_pending = True
        if schedule:
            self._post(self._drain)

    # -- Main thread ------------------------------------------------------------------------------

    def _drain(self) -> None:
        with self._lock:
            items = list(self._queue)
            self._queue.clear()
            self._drain_pending = False
            generation = self._generation
            dropped, self._dropped = self._dropped, 0
        if dropped:
            self._logger.warning(
                "Phone companion: %d phone signal(s) dropped (queue full).", dropped
            )
        if not self._running:
            return
        events = self._events()
        for queued_at, signal in items:
            if queued_at != generation or events is None:
                continue  # from before a break or session change: never act on it
            self._handle(events, signal)
        link = self._link
        if (
            dropped
            and events is not None
            and link is not None
            and link.episode_started_at() is None
        ):
            events.phone_episode_ended()  # a lost "cleared" mustn't leave it open
        self._update_monitored()

    def _handle(self, events: PhoneEvents, signal: PhoneSignal) -> None:
        kind = signal.kind
        if kind is SignalKind.PHONE_DISTRACTION:
            events.phone_distraction(signal.at)
        elif kind is SignalKind.PHONE_CLEARED:
            events.phone_episode_ended()
        elif kind is SignalKind.MONITORING_UNAVAILABLE:
            events.phone_episode_ended()  # ends as unknown: never counted as focus
            self._logger.info("Phone companion: monitoring unavailable (%s).", signal.reason)
        elif kind is SignalKind.PHONE_USAGE_THRESHOLD:
            if signal.used_seconds is not None:
                events.phone_usage(signal.used_seconds)
        elif kind is SignalKind.STALE_EVENT:
            self._logger.info("Phone companion: ignored a late phone event (%s).", signal.reason)
        elif kind is SignalKind.MONITORING_ACTIVE:
            self._logger.info("Phone companion: monitoring active.")
        elif kind is SignalKind.MONITORING_DORMANT:
            self._logger.debug("Phone companion: phone screen off.")

    def _update_monitored(self) -> None:
        status = self._link.status() if self._link is not None else self._hub.status()
        self._set_monitored(
            self._study == "studying"
            and status.platform is Platform.ANDROID
            and status.monitoring in (Monitoring.ACTIVE, Monitoring.DORMANT)
        )

    def _set_monitored(self, monitored: bool) -> None:
        if monitored == self._monitored:
            return
        self._monitored = monitored
        events = self._events()
        if events is not None:
            events.set_phone_monitored(monitored)

    # -- Internals -----------------------------------------------------------------------------

    _host: str | None = None

    def _ensure_link(self) -> LinkLike | None:
        if not self._running:
            return None
        if self._link is not None:
            return self._link
        host = self._address_finder()
        if host is None:
            self._problem = "No local network connection was found."
            return None
        self._host = host
        link = self._link_factory(
            self._hub,
            self._credentials,
            self._offers,
            confirm=self._confirm,
            on_signals=self._signals,
            on_paired=self._paired,
            on_unpaired=self._unpaired,
            on_change=self._changed,
            logger=self._logger,
            host=host,
            port=self._port,
            clock=self._clock,
        )
        try:
            link.start()
        except TlsUnavailableError:
            self._problem = "This version of Anki can't run the phone companion (Anki 25.07+)."
            self._logger.warning("Phone companion unavailable: no TLS-PSK support.")
            link.stop()
            return None
        except Exception as exc:
            self._problem = "The phone companion couldn't start. See the add-on log."
            self._logger.warning("Phone companion couldn't start (%s).", type(exc).__name__)
            with contextlib.suppress(Exception):
                link.stop()
            return None
        self._problem = None
        self._link = link
        if self._study != "idle":
            try:
                link.set_study_state(self._study)
            except ListenerError as exc:
                self._problem = _listen_problem(str(exc))
        return link

    def _load_credential(self) -> None:
        try:
            folder = self._folder(False)
            record = read_companion_credential(folder) if folder is not None else None
            credential = DeviceCredential.from_record(record) if record is not None else None
        except (StorageError, ValueError, KeyError) as exc:
            self._logger.warning(
                "Phone companion: the saved pairing can't be used (%s); pair again.",
                type(exc).__name__,
            )
            credential = None
        if credential is not None:
            self._credentials.replace(credential)

    def _delete_credential(self) -> None:
        try:
            folder = self._folder(False)
            if folder is not None:
                delete_companion_credential(folder)
        except StorageError as exc:
            self._problem = "The pairing key couldn't be deleted. See the add-on log."
            self._logger.warning("Phone companion: %s.", exc)  # fixed text, no user content


def _address(host: str, port: int) -> str | None:
    if not host:
        return None
    return f"[{host}]:{port}" if ":" in host else f"{host}:{port}"


def _listen_problem(error: str) -> str:
    if error in ("OSError", "PermissionError") or "AddrInUse" in error:
        return (
            "The phone companion's port is in use or blocked. Pick another "
            "mobile_companion_port in the config."
        )
    return "The phone companion couldn't listen on the local network. See the add-on log."


# -- Status text for the settings and pairing windows (no Qt; tested directly) -----------------

CAPABILITIES = (
    "Android: reports when you open apps you picked on the phone, and when you stop. "
    "iPhone: reports only when your picked apps reach a total time this session "
    "(10 s, 30 s, 1 min, 2 min, 3 min); iOS can't tell when you stop."
)
"""What each phone can report. iPhone app blocking is set up on the phone only."""

_MONITORING_WORDS = {
    Monitoring.OFF: "monitors only while you review",
    Monitoring.NO_PHONE: "no phone paired",
    Monitoring.WAITING: "waiting for the phone",
    Monitoring.ACTIVE: "monitoring",
    Monitoring.DORMANT: "monitoring (phone screen off)",
    Monitoring.UNCONFIRMED: "reports usage totals (can't confirm it's watching)",
    Monitoring.UNAVAILABLE: "monitoring unavailable",
}
_REASON_WORDS = {
    "permission_revoked": "permission turned off on the phone",
    "not_authorized": "permission not given on the phone",
    "unsupported": "not supported by the phone",
    "paused_by_user": "paused on the phone",
    "system": "stopped by the phone's system",
    "link_lost": "connection lost",
    "unpaired": "unpaired",
}
_PLATFORM_WORDS = {Platform.ANDROID: "Android phone", Platform.IPHONE: "iPhone"}


def describe_status(status: CompanionStatus | None, *, turned_on: bool) -> str:
    """One line for the settings window: paired, connected and monitoring, kept distinct."""
    if status is None:
        return "Not running: turn it on and save." if turned_on else "Off."
    if status.problem:
        return status.problem
    if not status.paired:
        return "No phone paired yet."
    phone = _PLATFORM_WORDS.get(status.platform, "Phone") if status.platform else "Phone"
    parts = [f"{phone} paired", "connected" if status.connected else "not connected"]
    words = _MONITORING_WORDS.get(status.monitoring, str(status.monitoring))
    if status.monitoring is Monitoring.UNAVAILABLE and status.reason:
        words += f" ({_REASON_WORDS.get(status.reason, 'unknown reason')})"
    parts.append(words)
    return ", ".join(parts) + "."
