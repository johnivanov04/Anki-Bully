"""Wire format of the phone companion link (protocol version 1). Pure Python.

Frames are a 2-byte big-endian length followed by one UTF-8 JSON object of
at most ``MAX_FRAME`` bytes. Every message type has an exact set of allowed
keys and every value is a bounded number or one of a fixed set of words, so
the format itself can't carry app names, package or bundle identifiers,
URLs or other free text. Anything else is a :class:`ProtocolError`, which
closes the connection.

The phone never sends wall-clock times. Event times travel as ``age_ms``:
how long ago, on the phone's monotonic clock, the event happened. The
desktop subtracts it from its own monotonic clock, so clock differences
between the devices don't matter.

Consolidated from the Phase 6A/6B prototype (``mobile/prototype``), which
the native Android (Bouncy Castle) and iPhone (Network.framework) spikes
were tested against; the wire format is unchanged.
"""

from __future__ import annotations

import json
import re
import struct
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

PROTOCOL_VERSION = 1
SUPPORTED_VERSIONS = frozenset({1})
MAX_FRAME = 1024
MAX_SEQ = 2**53 - 1  # exact in JSON numbers on every platform
MAX_AGE_MS = 24 * 3600 * 1000

_HEX16 = re.compile(r"[0-9a-f]{32}")  # 16 random bytes, lowercase hex
_TOKEN = re.compile(r"[A-Za-z0-9_-]{43}")  # 32 random bytes, base64url without padding
_DEVICE_ID = re.compile(r"d\.[A-Za-z0-9_-]{22}")


class ProtocolError(Exception):
    """A frame or message that doesn't follow the protocol."""


# -- Field validators ----------------------------------------------------------


def _int(lo: int, hi: int) -> Any:
    def check(value: object) -> bool:
        return type(value) is int and lo <= value <= hi

    return check


def _word(*allowed: str) -> Any:
    def check(value: object) -> bool:
        return isinstance(value, str) and value in allowed

    return check


def _pattern(regex: re.Pattern[str]) -> Any:
    def check(value: object) -> bool:
        return isinstance(value, str) and regex.fullmatch(value) is not None

    return check


def _caps(value: object) -> bool:
    return (
        isinstance(value, list)
        and len(value) <= 4
        and len(set(value)) == len(value)
        and all(isinstance(v, str) and v in CAPABILITIES for v in value)
    )


SEQ = _int(1, MAX_SEQ)
AGE = _int(0, MAX_AGE_MS)
CAPABILITIES = frozenset({"phone_use", "cleared", "usage_threshold"})
"""What a phone can report.

``phone_use`` / ``cleared`` (Android): continuous episodes, start and end.
``usage_threshold`` (iPhone): only that cumulative use of the chosen apps in
the current session reached N seconds. iOS has no "stopped using it" event,
and its monitor runs only for a moment per threshold, so such a phone is
silent between events and never sends ``cleared`` (6B.1, measured).
"""
MAX_USED_SECONDS = 4 * 3600

STUDY_STATES = ("idle", "studying", "break")
UNAVAILABLE_REASONS = (
    "permission_revoked",  # usage access / Screen Time authorization withdrawn
    "not_authorized",  # never granted
    "unsupported",  # the platform can't provide the signal
    "paused_by_user",  # the user paused monitoring on the phone
    "system",  # the OS stopped the monitor (battery saver, process killed, ...)
)
BYE_REASONS = (
    "unpaired",
    "disabled",
    "replaced",
    "unsupported_version",
    "protocol_error",
    "session_end",  # break or end of the study session: the listener is closing
)
MONITORING_STATES = (
    "active",  # monitoring works and the screen is on
    "dormant",  # confirmed screen off: the phone can't be in use; heartbeats may pause
    "unavailable",  # the phone can't tell (with a reason); never means "no distraction"
)
MAX_LEASE_SECONDS = 600

# message type -> {key: validator}; every key is required unless listed in OPTIONAL.
PHONE_MESSAGES: dict[str, dict[str, Any]] = {
    "hello": {"v": _int(1, 255), "epoch": _pattern(_HEX16), "caps": _caps},
    "status": {
        "seq": SEQ,
        "monitoring": _word(*MONITORING_STATES),
        "reason": _word(*UNAVAILABLE_REASONS),
    },
    "distraction": {"seq": SEQ, "age_ms": AGE, "session": _pattern(_HEX16)},
    "cleared": {"seq": SEQ, "age_ms": AGE, "session": _pattern(_HEX16)},
    "usage": {
        "seq": SEQ,
        "age_ms": AGE,
        "session": _pattern(_HEX16),
        "used_s": _int(1, MAX_USED_SECONDS),  # cumulative use this session reached this
    },
    "hb": {},
    "unpair": {"seq": SEQ},
    "pair": {"v": _int(1, 255), "nonce": _pattern(_HEX16)},
}
DESKTOP_MESSAGES: dict[str, dict[str, Any]] = {
    "welcome": {"v": _int(1, 255), "acked": _int(0, MAX_SEQ)},
    "study": {
        "state": _word(*STUDY_STATES),
        "session": _pattern(_HEX16),
        "lease": _int(0, MAX_LEASE_SECONDS),  # monitor only until this many seconds pass unrenewed
    },
    "ack": {"seq": SEQ},
    "bye": {"reason": _word(*BYE_REASONS)},
    "paired": {"device": _pattern(_DEVICE_ID), "key": _pattern(_TOKEN)},
}
OPTIONAL: dict[str, frozenset[str]] = {
    "status": frozenset({"reason"}),  # only with monitoring == "unavailable"
    "study": frozenset({"session"}),  # absent while idle
}


@dataclass(frozen=True)
class Message:
    type: str
    fields: Mapping[str, Any]

    def __getitem__(self, key: str) -> Any:
        return self.fields[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.fields.get(key, default)


def validate(raw: object, schema: Mapping[str, Mapping[str, Any]]) -> Message:
    if not isinstance(raw, dict):
        raise ProtocolError("not an object")
    kind = raw.get("t")
    if not isinstance(kind, str) or kind not in schema:
        raise ProtocolError("unknown message type")
    fields = {k: v for k, v in raw.items() if k != "t"}
    spec = schema[kind]
    optional = OPTIONAL.get(kind, frozenset())
    unknown = fields.keys() - spec.keys()
    missing = spec.keys() - optional - fields.keys()
    if unknown or missing:
        raise ProtocolError(f"{kind}: unexpected or missing keys")
    for key, value in fields.items():
        if not spec[key](value):
            raise ProtocolError(f"{kind}: invalid {key}")
    if kind == "status" and (fields["monitoring"] == "unavailable") != ("reason" in fields):
        raise ProtocolError("status: reason goes with unavailable only")
    if kind == "study" and (fields["state"] == "idle") == ("session" in fields):
        raise ProtocolError("study: session goes with studying or break only")
    if kind == "study" and (fields["state"] == "idle") != (fields["lease"] == 0):
        raise ProtocolError("study: a lease goes with studying or break only")
    return Message(kind, fields)


def encode(kind: str, schema: Mapping[str, Mapping[str, Any]], **fields: Any) -> bytes:
    """Encode one frame, validating it first so a sender can't emit a bad message."""
    validate({"t": kind, **fields}, schema)
    body = json.dumps({"t": kind, **fields}, separators=(",", ":")).encode()
    if len(body) > MAX_FRAME:
        raise ProtocolError("frame too large")
    return struct.pack(">H", len(body)) + body


def decode_body(body: bytes, schema: Mapping[str, Mapping[str, Any]]) -> Message:
    if len(body) > MAX_FRAME:
        raise ProtocolError("frame too large")
    try:
        raw = json.loads(body.decode("utf-8"), parse_constant=_reject_constant)
    except (UnicodeDecodeError, ValueError) as e:
        raise ProtocolError("malformed JSON") from e
    return validate(raw, schema)


def _reject_constant(name: str) -> None:
    raise ValueError(name)  # NaN, Infinity


class FrameReader:
    """Reassembles frames from a byte stream."""

    def __init__(self) -> None:
        self._buffer = bytearray()

    def feed(self, data: bytes) -> list[bytes]:
        self._buffer += data
        frames: list[bytes] = []
        while len(self._buffer) >= 2:
            (length,) = struct.unpack(">H", self._buffer[:2])
            if length > MAX_FRAME:
                raise ProtocolError("frame too large")
            if len(self._buffer) < 2 + length:
                break
            frames.append(bytes(self._buffer[2 : 2 + length]))
            del self._buffer[: 2 + length]
        return frames
