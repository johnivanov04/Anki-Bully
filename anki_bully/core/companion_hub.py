"""The desktop's view of the paired phone: a pure state machine (no sockets, no threads).

The hub turns validated phone messages into a small set of desktop signals
that :mod:`..integration.companion` feeds into the existing pipeline
(docs/MOBILE.md §9):

* ``PHONE_DISTRACTION`` (Android): a phone-use episode began →
  ``ReviewSessionTracker.record_distraction(DistractionKind.PHONE, ...)``.
  At most one per episode, however many times the phone repeats it.
* ``PHONE_CLEARED``: the phone confirmed the episode ended.
* ``MONITORING_UNAVAILABLE``: the phone can't currently tell. This is never
  "no distraction": an open phone episode ends as *unknown*, and the report
  counts the time as unmonitored for the phone.
* ``MONITORING_ACTIVE``: monitoring works (again).
* ``PHONE_USAGE_THRESHOLD`` (iPhone): cumulative use of the chosen apps in
  this session reached ``used_seconds``. A point event: it never opens an
  episode, has no end and no duration, and says nothing about whether the
  phone is in use right now. Each threshold counts at most once per session.
* ``STALE_EVENT``: an event that arrived too late to act on (logged, counted).

Rules that make the link robust:

* The desktop decides when monitoring is allowed. It tells phones the study
  state (``idle``/``studying``/``break``) level-triggered, with a random
  token per study session; events with another token are ignored, so a late
  event can't leak into a later session.
* Sequence numbers per phone process (``epoch``) make delivery idempotent:
  a resent or replayed message is acknowledged again and otherwise ignored.
* Times arrive as ``age_ms`` and are converted to the desktop's monotonic
  clock; phone and desktop clocks never need to agree.
* Silence is not absence: no frame for ``heartbeat_timeout`` seconds makes
  monitoring unavailable (``link_lost``) until the phone is heard again.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum

from . import companion_protocol as protocol
from .companion_pairing import CredentialStore
from .companion_protocol import DESKTOP_MESSAGES, Message, ProtocolError

HEARTBEAT_TIMEOUT_SECONDS = 45.0
"""Phones send a heartbeat every 15 s while studying; three missed ones mean the link is lost."""
STALE_AFTER_SECONDS = 60.0
"""Events older than this when they arrive aren't acted on (an intervention would be wrong)."""
LEASE_SECONDS = 45
"""Phones stop monitoring if the desktop hasn't renewed the session for this long."""
LEASE_RENEW_SECONDS = 15.0


class SignalKind(StrEnum):
    PHONE_DISTRACTION = "phone_distraction"
    PHONE_CLEARED = "phone_cleared"
    PHONE_USAGE_THRESHOLD = "phone_usage_threshold"
    MONITORING_ACTIVE = "monitoring_active"
    MONITORING_UNAVAILABLE = "monitoring_unavailable"
    MONITORING_DORMANT = "monitoring_dormant"  # confirmed screen off
    STALE_EVENT = "stale_event"


@dataclass(frozen=True)
class PhoneSignal:
    kind: SignalKind
    at: float
    """Desktop monotonic time the signal refers to (for distractions: when the phone saw it)."""
    reason: str | None = None
    used_seconds: int | None = None
    """For ``PHONE_USAGE_THRESHOLD``: the cumulative-use threshold reached."""


MAX_THRESHOLDS_PER_SESSION = 64
"""More distinct thresholds than any schedule needs; the rest are ignored."""


class Monitoring(StrEnum):
    """What the desktop would show next to "Phone companion"."""

    OFF = "off"  # not studying: phones are told not to monitor
    NO_PHONE = "no_phone"
    WAITING = "waiting"  # studying, no phone has reported monitoring yet
    ACTIVE = "active"
    DORMANT = "dormant"  # confirmed screen off (and still connected)
    UNCONFIRMED = "unconfirmed"  # an iPhone said it started monitoring; it's silent in between
    UNAVAILABLE = "unavailable"


@dataclass
class _Device:
    connected: bool = False
    epoch: str | None = None
    last_seq: int = 0
    caps: frozenset[str] = frozenset()
    last_heard: float = 0.0
    reported: str | None = None  # the phone's own "active"/"unavailable"
    link_lost: bool = False
    in_episode: bool = False
    episode_at: float = 0.0
    """Desktop time the open Android episode began (for a tracker reinstalled meanwhile)."""
    reason: str | None = None
    """The last "unavailable" reason the phone gave, or ``link_lost``."""
    renewed_at: float = float("-inf")  # when the study state (lease) was last sent
    thresholds: set[tuple[str, int]] = field(default_factory=set)  # (session, used_s) seen

    @property
    def intermittent(self) -> bool:
        """An iPhone-style phone: it connects only to report, so silence isn't a lost link."""
        return "usage_threshold" in self.caps


@dataclass
class Outcome:
    replies: list[bytes] = field(default_factory=list)
    signals: list[PhoneSignal] = field(default_factory=list)
    close: bool = False
    unpaired: bool = False
    """The phone asked to be forgotten: its credential must be deleted from disk too."""


class Platform(StrEnum):
    """Learned from the capabilities a connected phone offers (never stored)."""

    ANDROID = "android"
    IPHONE = "iphone"


@dataclass(frozen=True)
class HubStatus:
    """What the settings window shows: paired, connected and monitoring are different things."""

    paired: bool
    connected: bool
    platform: Platform | None
    monitoring: Monitoring
    reason: str | None = None
    """Why monitoring is unavailable (a fixed word from the protocol), if it is."""


class CompanionHub:
    def __init__(
        self,
        clock: Callable[[], float],
        credentials: CredentialStore,
        *,
        heartbeat_timeout: float = HEARTBEAT_TIMEOUT_SECONDS,
        stale_after: float = STALE_AFTER_SECONDS,
    ) -> None:
        self._clock = clock
        self._credentials = credentials
        self._heartbeat_timeout = heartbeat_timeout
        self._stale_after = stale_after
        self._devices: dict[str, _Device] = {}
        self._state = "idle"
        self._session: str | None = None
        self._session_started = 0.0

    # -- Study state (from the add-on) -----------------------------------------

    @property
    def study_state(self) -> str:
        return self._state

    def set_study_state(self, state: str) -> dict[str, bytes]:
        """Change the study state; returns the message for every connected phone.

        ``studying`` after ``idle`` starts a new session token; ``break`` keeps
        it, so the phone resumes the same session afterwards. Any open phone
        episode ends without a signal: the tracker closes incidents itself on
        breaks and session ends.
        """
        if state not in protocol.STUDY_STATES:
            raise ValueError(state)
        if state == "studying" and self._state == "idle":
            self._session = secrets.token_hex(16)
            self._session_started = self._clock()
        if state == "idle":
            self._session = None
            for device in self._devices.values():
                device.thresholds.clear()
        self._state = state
        for device in self._devices.values():
            device.in_episode = False
        frame = self._study_frame()
        now = self._clock()
        frames = {}
        for device_id, device in self._devices.items():
            if device.connected:
                device.renewed_at = now
                frames[device_id] = frame
        return frames

    def due_renewals(self) -> dict[str, bytes]:
        """Lease renewals to send now (every ``LEASE_RENEW_SECONDS`` per connected phone)."""
        if self._session is None:
            return {}
        now = self._clock()
        frames = {}
        for device_id, device in self._devices.items():
            said_hello = device.connected and device.epoch is not None
            if said_hello and now - device.renewed_at >= LEASE_RENEW_SECONDS:
                device.renewed_at = now
                frames[device_id] = self._study_frame()
        return frames

    def _study_frame(self) -> bytes:
        if self._session is None:
            return protocol.encode("study", DESKTOP_MESSAGES, state="idle", lease=0)
        return protocol.encode(
            "study", DESKTOP_MESSAGES, state=self._state, session=self._session, lease=LEASE_SECONDS
        )

    # -- Connections (from the server) -----------------------------------------

    def on_connect(self, device_id: str) -> None:
        device = self._devices.setdefault(device_id, _Device())
        device.connected = True

    def on_disconnect(self, device_id: str) -> None:
        # Not "unavailable" yet: a quick reconnect shouldn't flap the status.
        # tick() declares the link lost after the heartbeat timeout.
        device = self._devices.get(device_id)
        if device is not None:
            device.connected = False

    def forget(self, device_id: str) -> list[PhoneSignal]:
        """The device was revoked or unpaired."""
        device = self._devices.pop(device_id, None)
        if device is None or self._state != "studying":
            return []
        return [PhoneSignal(SignalKind.MONITORING_UNAVAILABLE, self._clock(), "unpaired")]

    def on_message(self, device_id: str, message: Message) -> Outcome:
        device = self._devices.get(device_id)
        if device is None or not device.connected:
            raise ProtocolError("message from a device that isn't connected")
        now = self._clock()
        out = Outcome()
        # A phone that was monitoring and went quiet is back (not for a goodbye).
        restored = (
            device.link_lost
            and device.reported in ("active", "dormant")
            and message.type != "unpair"
        )
        device.last_heard = now
        device.link_lost = False

        if message.type == "hello":
            self._hello(device, message, out)
        elif device.epoch is None:
            raise ProtocolError("hello must come first")
        elif message.type != "hb":
            seq = message["seq"]
            out.replies.append(protocol.encode("ack", DESKTOP_MESSAGES, seq=seq))
            if seq <= device.last_seq:
                return out  # duplicate or replay: acknowledged again, otherwise ignored
            device.last_seq = seq
            handler = {
                "distraction": self._distraction,
                "cleared": self._cleared,
                "usage": self._usage,
                "status": self._status,
                "unpair": self._unpair,
            }[message.type]
            handler(device_id, device, message, now, out)

        if restored and device.reported == "active" and self._state == "studying":
            out.signals.insert(0, PhoneSignal(SignalKind.MONITORING_ACTIVE, now, "link_restored"))
        return out

    def _hello(self, device: _Device, message: Message, out: Outcome) -> None:
        if message["v"] not in protocol.SUPPORTED_VERSIONS:
            out.replies.append(
                protocol.encode("bye", DESKTOP_MESSAGES, reason="unsupported_version")
            )
            out.close = True
            return
        if message["epoch"] != device.epoch:
            # A new phone process (restart or crash): its unsent events are gone,
            # and its numbering starts again. The episode state can't be trusted.
            device.epoch = message["epoch"]
            device.last_seq = 0
            device.reported = None
            device.in_episode = False
        device.caps = frozenset(message["caps"])
        out.replies.append(
            protocol.encode(
                "welcome", DESKTOP_MESSAGES, v=protocol.PROTOCOL_VERSION, acked=device.last_seq
            )
        )
        out.replies.append(self._study_frame())
        device.renewed_at = self._clock()

    def _event_time(self, message: Message, now: float, out: Outcome) -> float | None:
        """Desktop time of a phone event, or ``None`` if it can't be acted on."""
        if self._state != "studying" or message["session"] != self._session:
            return None  # outside the session it was meant for: never act on it
        age: float = message["age_ms"] / 1000
        at = now - age
        if at < self._session_started:
            return None  # predates the session
        if age > self._stale_after:
            out.signals.append(PhoneSignal(SignalKind.STALE_EVENT, at, message.type))
            return None
        return at

    def _distraction(
        self, _id: str, device: _Device, message: Message, now: float, out: Outcome
    ) -> None:
        at = self._event_time(message, now, out)
        if at is None or device.in_episode:
            return
        device.in_episode = True
        device.episode_at = at
        out.signals.append(PhoneSignal(SignalKind.PHONE_DISTRACTION, at))

    def _cleared(
        self, _id: str, device: _Device, message: Message, now: float, out: Outcome
    ) -> None:
        at = self._event_time(message, now, out)
        if at is None or not device.in_episode:
            return
        device.in_episode = False
        out.signals.append(PhoneSignal(SignalKind.PHONE_CLEARED, at))

    def _usage(self, _id: str, device: _Device, message: Message, now: float, out: Outcome) -> None:
        if not device.intermittent:
            raise ProtocolError("usage from a phone that didn't offer usage_threshold")
        at = self._event_time(message, now, out)
        key = (message["session"], message["used_s"])
        if at is None or key in device.thresholds:
            return  # outside the session, stale, or this threshold was already reported
        if len(device.thresholds) >= MAX_THRESHOLDS_PER_SESSION:
            return
        device.thresholds.add(key)
        if device.reported is None:
            device.reported = "active"  # its schedule evidently runs (shown as unconfirmed)
        out.signals.append(
            PhoneSignal(SignalKind.PHONE_USAGE_THRESHOLD, at, used_seconds=message["used_s"])
        )

    def _status(
        self, _id: str, device: _Device, message: Message, now: float, out: Outcome
    ) -> None:
        previous = device.reported
        device.reported = message["monitoring"]
        device.reason = message.get("reason")
        if self._state != "studying" or previous == device.reported:
            return
        if device.reported == "active":
            out.signals.append(PhoneSignal(SignalKind.MONITORING_ACTIVE, now))
        elif device.reported == "dormant":
            if device.in_episode:  # the screen went off: phone use has ended (confirmed)
                device.in_episode = False
                out.signals.append(PhoneSignal(SignalKind.PHONE_CLEARED, now, "screen_off"))
            out.signals.append(PhoneSignal(SignalKind.MONITORING_DORMANT, now))
        else:
            device.in_episode = False  # ends as unknown, not as "cleared"
            out.signals.append(
                PhoneSignal(SignalKind.MONITORING_UNAVAILABLE, now, message["reason"])
            )

    def _unpair(self, device_id: str, _d: _Device, _m: Message, _now: float, out: Outcome) -> None:
        self._credentials.revoke(device_id)
        out.unpaired = True
        out.signals.extend(self.forget(device_id))
        out.replies.append(protocol.encode("bye", DESKTOP_MESSAGES, reason="unpaired"))
        out.close = True

    # -- Time (from the add-on's 1 s timer) ------------------------------------

    def tick(self) -> list[PhoneSignal]:
        now = self._clock()
        signals: list[PhoneSignal] = []
        for device in self._devices.values():
            if device.epoch is None or device.link_lost or device.intermittent:
                continue
            if device.reported == "dormant" and device.connected:
                continue  # screen off: heartbeats may pause (Doze); a closed socket still counts
            if now - device.last_heard > self._heartbeat_timeout:
                device.link_lost = True
                device.reason = "link_lost"
                if self._state == "studying" and device.reported in ("active", "dormant"):
                    device.in_episode = False
                    signals.append(PhoneSignal(SignalKind.MONITORING_UNAVAILABLE, now, "link_lost"))
        return signals

    def monitoring(self) -> Monitoring:
        if self._state != "studying":
            return Monitoring.OFF
        if len(self._credentials) == 0:
            return Monitoring.NO_PHONE
        statuses = [
            _status_word(d)
            for i, d in self._devices.items()
            if self._credentials.get(i) is not None and d.epoch is not None
        ]
        if "active" in statuses:
            return Monitoring.ACTIVE
        if "dormant" in statuses:
            return Monitoring.DORMANT
        if "unconfirmed" in statuses:
            return Monitoring.UNCONFIRMED
        if any(s in ("unavailable", "lost") for s in statuses):
            return Monitoring.UNAVAILABLE
        return Monitoring.WAITING

    def in_episode(self) -> bool:
        return any(d.in_episode for d in self._devices.values())

    def episode_started_at(self) -> float | None:
        """When the open Android episode began (desktop time), or ``None``."""
        starts = [d.episode_at for d in self._devices.values() if d.in_episode]
        return min(starts) if starts else None

    def status(self) -> HubStatus:
        paired = self._credentials.current
        device = self._devices.get(paired.device_id) if paired is not None else None
        platform = None
        if device is not None and device.epoch is not None:
            platform = Platform.IPHONE if device.intermittent else Platform.ANDROID
        monitoring = self.monitoring()
        reason = None
        if monitoring is Monitoring.UNAVAILABLE and device is not None:
            reason = device.reason
        return HubStatus(
            paired=paired is not None,
            connected=device is not None and device.connected,
            platform=platform,
            monitoring=monitoring,
            reason=reason,
        )


def _status_word(device: _Device) -> str | None:
    if device.link_lost:
        return "lost"
    if device.intermittent and device.reported == "active":
        return "unconfirmed"
    return device.reported
