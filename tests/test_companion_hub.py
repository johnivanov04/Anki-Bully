"""The companion hub (Phase 6C), driven by a fake clock: no sockets, no sleeping.

Ported from the Phase 6A/6B prototype's tests, now against the production module."""

from __future__ import annotations

import json
import struct

import pytest

from anki_bully.core import companion_protocol as protocol
from anki_bully.core.companion_hub import (
    HEARTBEAT_TIMEOUT_SECONDS,
    LEASE_RENEW_SECONDS,
    LEASE_SECONDS,
    STALE_AFTER_SECONDS,
    CompanionHub,
    Monitoring,
    SignalKind,
)
from anki_bully.core.companion_pairing import CredentialStore, DeviceCredential
from anki_bully.core.companion_protocol import DESKTOP_MESSAGES, Message, ProtocolError

EPOCH = "a" * 32


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def decode(frame: bytes) -> Message:
    (length,) = struct.unpack(">H", frame[:2])
    return protocol.decode_body(frame[2 : 2 + length], DESKTOP_MESSAGES)


def msg(kind: str, **fields: object) -> Message:
    return protocol.validate({"t": kind, **fields}, protocol.PHONE_MESSAGES)


class Rig:
    def __init__(self, caps: tuple[str, ...] = ("phone_use", "cleared")) -> None:
        self.clock = Clock()
        self.credentials = CredentialStore()
        self.device = DeviceCredential.new()
        self.credentials.replace(self.device)
        self.hub = CompanionHub(self.clock, self.credentials)
        self.seq = 0
        self.caps = caps

    def connect(self, epoch: str = EPOCH) -> list[Message]:
        self.hub.on_connect(self.device.device_id)
        out = self.hub.on_message(
            self.device.device_id, msg("hello", v=1, epoch=epoch, caps=list(self.caps))
        )
        return [decode(f) for f in out.replies]

    def study(self, state: str = "studying") -> None:
        self.hub.set_study_state(state)

    @property
    def session(self) -> str:
        session = self.hub._session
        assert session is not None
        return session

    def send(self, kind: str, *, seq: int | None = None, **fields: object) -> list[SignalKind]:
        if seq is None:
            self.seq += 1
            seq = self.seq
        if kind in ("distraction", "cleared", "usage"):
            fields.setdefault("session", self.session)
            fields.setdefault("age_ms", 0)
        out = self.hub.on_message(self.device.device_id, msg(kind, seq=seq, **fields))
        return [s.kind for s in out.signals]

    def status(self, monitoring: str, reason: str | None = None) -> list[SignalKind]:
        if reason is None:
            return self.send("status", monitoring=monitoring)
        return self.send("status", monitoring=monitoring, reason=reason)


def test_hello_gets_a_welcome_and_the_study_state() -> None:
    rig = Rig()
    rig.study()
    replies = rig.connect()
    assert [m.type for m in replies] == ["welcome", "study"]
    assert replies[0]["acked"] == 0
    assert replies[1]["state"] == "studying"
    assert replies[1]["session"] == rig.session


def test_messages_before_hello_are_a_protocol_error() -> None:
    rig = Rig()
    rig.hub.on_connect(rig.device.device_id)
    with pytest.raises(ProtocolError):
        rig.hub.on_message(rig.device.device_id, msg("unpair", seq=1))


def test_one_distraction_signal_per_episode() -> None:
    rig = Rig()
    rig.study()
    rig.connect()
    assert rig.send("distraction") == [SignalKind.PHONE_DISTRACTION]
    assert rig.send("distraction") == []  # still the same episode
    assert rig.send("cleared") == [SignalKind.PHONE_CLEARED]
    assert rig.send("cleared") == []
    assert rig.send("distraction") == [SignalKind.PHONE_DISTRACTION]  # a new episode


def test_duplicates_and_replays_are_acknowledged_but_ignored() -> None:
    rig = Rig()
    rig.study()
    rig.connect()
    assert rig.send("distraction", seq=5) == [SignalKind.PHONE_DISTRACTION]
    rig.send("cleared", seq=6)
    out = rig.hub.on_message(
        rig.device.device_id, msg("distraction", seq=5, age_ms=0, session=rig.session)
    )
    assert out.signals == []
    assert [decode(f)["seq"] for f in out.replies] == [5]  # re-acknowledged
    assert rig.send("distraction", seq=4) == []  # older still: ignored


def test_reconnecting_reports_what_was_already_acknowledged() -> None:
    rig = Rig()
    rig.study()
    rig.connect()
    rig.send("distraction", seq=7)
    rig.hub.on_disconnect(rig.device.device_id)
    assert rig.connect()[0]["acked"] == 7  # same process: resend only what's newer
    assert rig.connect(epoch="b" * 32)[0]["acked"] == 0  # restarted app: numbering restarts
    assert rig.send("distraction", seq=1) == [SignalKind.PHONE_DISTRACTION]


def test_event_time_uses_the_desktop_clock_minus_the_age() -> None:
    rig = Rig()
    rig.study()
    rig.connect()
    rig.clock.now += 100
    out = rig.hub.on_message(
        rig.device.device_id, msg("distraction", seq=1, age_ms=2500, session=rig.session)
    )
    assert out.signals[0].at == pytest.approx(rig.clock.now - 2.5)


def test_stale_events_are_reported_but_never_acted_on() -> None:
    rig = Rig()
    rig.study()
    rig.connect()
    rig.clock.now += STALE_AFTER_SECONDS * 3
    age = int((STALE_AFTER_SECONDS + 1) * 1000)
    assert rig.send("distraction", age_ms=age) == [SignalKind.STALE_EVENT]
    assert not rig.hub.in_episode()


def test_events_outside_their_session_are_ignored() -> None:
    rig = Rig()
    rig.connect()
    rig.study()
    old_session = rig.session
    rig.study("idle")
    rig.study()
    assert rig.session != old_session  # a fresh random token per study session
    assert rig.send("distraction", session=old_session) == []
    rig.clock.now += 5
    assert rig.send("distraction", age_ms=10_000) == []  # predates this session
    rig.study("idle")
    assert rig.hub._session is None


def test_breaks_pause_monitoring_and_keep_the_session() -> None:
    rig = Rig()
    rig.study()
    rig.connect()
    session = rig.session
    rig.send("distraction")
    frames = rig.hub.set_study_state("break")
    assert decode(frames[rig.device.device_id])["state"] == "break"
    assert not rig.hub.in_episode()  # the tracker closes the incident itself on a break
    assert rig.send("distraction") == []
    assert rig.hub.monitoring() is Monitoring.OFF
    rig.study()
    assert rig.session == session
    assert rig.send("distraction") == [SignalKind.PHONE_DISTRACTION]


def test_unavailable_monitoring_is_not_the_absence_of_distraction() -> None:
    rig = Rig()
    rig.study()
    rig.connect()
    assert rig.hub.monitoring() is Monitoring.WAITING
    assert rig.status("active") == [SignalKind.MONITORING_ACTIVE]
    assert rig.hub.monitoring() is Monitoring.ACTIVE
    rig.send("distraction")
    assert rig.status("unavailable", "permission_revoked") == [SignalKind.MONITORING_UNAVAILABLE]
    assert not rig.hub.in_episode()  # ended as unknown, without a "cleared" signal
    assert rig.hub.monitoring() is Monitoring.UNAVAILABLE


def test_silence_makes_monitoring_unavailable_until_the_phone_is_heard() -> None:
    rig = Rig()
    rig.study()
    rig.connect()
    rig.status("active")
    rig.send("distraction")
    rig.clock.now += HEARTBEAT_TIMEOUT_SECONDS - 1
    assert rig.hub.tick() == []
    rig.clock.now += 2
    signals = rig.hub.tick()
    assert [(s.kind, s.reason) for s in signals] == [
        (SignalKind.MONITORING_UNAVAILABLE, "link_lost")
    ]
    assert rig.hub.tick() == []  # reported once
    assert not rig.hub.in_episode()
    out = rig.hub.on_message(rig.device.device_id, msg("hb"))
    assert [(s.kind, s.reason) for s in out.signals] == [
        (SignalKind.MONITORING_ACTIVE, "link_restored")
    ]


def test_a_link_lost_before_the_first_status_gives_one_signal() -> None:
    rig = Rig()
    rig.study()
    rig.connect()
    rig.clock.now += HEARTBEAT_TIMEOUT_SECONDS + 1
    assert rig.hub.tick() == []  # nothing was being monitored yet
    assert rig.status("active") == [SignalKind.MONITORING_ACTIVE]


def test_a_brief_disconnect_does_not_flap_the_status() -> None:
    rig = Rig()
    rig.study()
    rig.connect()
    rig.status("active")
    rig.hub.on_disconnect(rig.device.device_id)
    rig.clock.now += 5
    assert rig.hub.tick() == []
    assert rig.hub.monitoring() is Monitoring.ACTIVE


def test_unpair_revokes_the_credential_and_closes() -> None:
    rig = Rig()
    rig.study()
    rig.connect()
    out = rig.hub.on_message(rig.device.device_id, msg("unpair", seq=1))
    assert out.close
    assert decode(out.replies[-1]) == Message("bye", {"reason": "unpaired"})
    assert rig.credentials.get(rig.device.device_id) is None
    assert [s.reason for s in out.signals] == ["unpaired"]
    assert rig.hub.monitoring() is Monitoring.NO_PHONE


def test_unpairing_after_a_quiet_spell_is_not_a_restoration() -> None:
    rig = Rig()
    rig.study()
    rig.connect()
    rig.status("active")
    rig.clock.now += HEARTBEAT_TIMEOUT_SECONDS + 1
    rig.hub.tick()
    out = rig.hub.on_message(rig.device.device_id, msg("unpair", seq=99))
    assert [(s.kind, s.reason) for s in out.signals] == [
        (SignalKind.MONITORING_UNAVAILABLE, "unpaired")
    ]


def test_unsupported_versions_are_turned_away() -> None:
    rig = Rig()
    rig.hub.on_connect(rig.device.device_id)
    out = rig.hub.on_message(rig.device.device_id, msg("hello", v=2, epoch=EPOCH, caps=[]))
    assert out.close
    assert decode(out.replies[0])["reason"] == "unsupported_version"


def test_status_changes_while_not_studying_produce_no_signals() -> None:
    rig = Rig()
    rig.connect()
    assert rig.status("unavailable", "paused_by_user") == []
    assert json.loads(json.dumps(rig.hub.monitoring())) == "off"


def test_leases_are_granted_while_studying_and_renewed() -> None:
    rig = Rig()
    rig.study()
    study = rig.connect()[1]
    assert study["lease"] == LEASE_SECONDS
    assert LEASE_RENEW_SECONDS * 2 < LEASE_SECONDS  # one lost renewal doesn't end monitoring
    assert rig.hub.due_renewals() == {}
    rig.clock.now += LEASE_RENEW_SECONDS
    renewals = rig.hub.due_renewals()
    assert decode(renewals[rig.device.device_id])["lease"] == LEASE_SECONDS
    assert rig.hub.due_renewals() == {}  # once per interval


def test_no_lease_while_idle_and_none_for_disconnected_phones() -> None:
    rig = Rig()
    replies = rig.connect()
    assert replies[1] == Message("study", {"state": "idle", "lease": 0})
    rig.clock.now += LEASE_RENEW_SECONDS
    assert rig.hub.due_renewals() == {}  # nothing to renew outside a session
    rig.study()
    rig.hub.on_disconnect(rig.device.device_id)
    rig.clock.now += LEASE_RENEW_SECONDS
    assert rig.hub.due_renewals() == {}


def test_screen_off_is_dormant_not_unavailable() -> None:
    rig = Rig()
    rig.study()
    rig.connect()
    rig.status("active")
    rig.send("distraction")
    assert rig.status("dormant") == [SignalKind.PHONE_CLEARED, SignalKind.MONITORING_DORMANT]
    assert rig.hub.monitoring() is Monitoring.DORMANT
    rig.clock.now += HEARTBEAT_TIMEOUT_SECONDS * 3
    assert rig.hub.tick() == []  # still connected: a quiet, sleeping phone is not lost
    assert rig.status("active") == [SignalKind.MONITORING_ACTIVE]


def test_a_dormant_phone_that_disconnects_is_eventually_unavailable() -> None:
    rig = Rig()
    rig.study()
    rig.connect()
    rig.status("dormant")
    rig.hub.on_disconnect(rig.device.device_id)
    rig.clock.now += HEARTBEAT_TIMEOUT_SECONDS + 1
    signals = rig.hub.tick()
    assert [(s.kind, s.reason) for s in signals] == [
        (SignalKind.MONITORING_UNAVAILABLE, "link_lost")
    ]
    assert rig.hub.monitoring() is Monitoring.UNAVAILABLE


# -- iPhone: cumulative usage thresholds (6B.1) ---------------------------------------

IPHONE = ("usage_threshold",)


def test_each_usage_threshold_counts_once_per_session() -> None:
    rig = Rig(IPHONE)
    rig.study()
    rig.connect()
    out = rig.hub.on_message(
        rig.device.device_id, msg("usage", seq=1, age_ms=0, session=rig.session, used_s=10)
    )
    assert [(s.kind, s.used_seconds) for s in out.signals] == [
        (SignalKind.PHONE_USAGE_THRESHOLD, 10)
    ]
    assert rig.send("usage", used_s=10) == []  # a duplicate callback with a new number
    assert rig.send("usage", used_s=30) == [SignalKind.PHONE_USAGE_THRESHOLD]
    assert not rig.hub.in_episode()  # a point event: never an open episode


def test_a_new_process_resending_a_threshold_is_still_one_signal() -> None:
    rig = Rig(IPHONE)
    rig.study()
    rig.connect(epoch="a" * 32)
    assert rig.send("usage", used_s=10) == [SignalKind.PHONE_USAGE_THRESHOLD]
    rig.hub.on_disconnect(rig.device.device_id)
    rig.connect(epoch="b" * 32)  # the extension runs as a new process each time
    rig.seq = 0
    assert rig.send("usage", used_s=10) == []


def test_usage_thresholds_belong_to_their_session() -> None:
    rig = Rig(IPHONE)
    rig.study()
    rig.connect()
    old = rig.session
    rig.study("break")
    assert rig.send("usage", used_s=10) == []  # not acted on during a break
    rig.study("studying")  # the same session resumes
    assert rig.send("usage", used_s=10) == [SignalKind.PHONE_USAGE_THRESHOLD]
    rig.study("idle")
    rig.study("studying")  # a new session: thresholds count again, the old token doesn't
    assert rig.send("usage", used_s=30, session=old) == []
    assert rig.send("usage", used_s=10) == [SignalKind.PHONE_USAGE_THRESHOLD]


def test_usage_from_before_the_session_is_ignored() -> None:
    rig = Rig(IPHONE)
    rig.study()
    rig.connect()
    rig.clock.now += 5
    assert rig.send("usage", used_s=10, age_ms=6000) == []  # dated before the session began


def test_usage_needs_the_capability() -> None:
    rig = Rig()  # an Android-style phone
    rig.study()
    rig.connect()
    with pytest.raises(ProtocolError):
        rig.send("usage", used_s=10)


def test_an_iphone_is_silent_between_events_without_being_lost() -> None:
    rig = Rig(IPHONE)
    rig.study()
    rig.connect()
    rig.status("active")  # the app started the Screen Time schedule
    rig.hub.on_disconnect(rig.device.device_id)
    rig.clock.now += HEARTBEAT_TIMEOUT_SECONDS * 10
    assert rig.hub.tick() == []
    assert rig.hub.monitoring() is Monitoring.UNCONFIRMED  # never shown as confirmed active


def test_iphone_revocation_is_reported_as_unavailable() -> None:
    rig = Rig(IPHONE)
    rig.study()
    rig.connect()
    rig.status("active")
    assert rig.status("unavailable", "permission_revoked") == [SignalKind.MONITORING_UNAVAILABLE]
    assert rig.hub.monitoring() is Monitoring.UNAVAILABLE


def test_thresholds_per_session_are_bounded() -> None:
    rig = Rig(IPHONE)
    rig.study()
    rig.connect()
    signals = [rig.send("usage", used_s=n) for n in range(1, 101)]
    assert sum(len(s) for s in signals) == 64
