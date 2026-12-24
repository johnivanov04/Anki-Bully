"""Pairing offers, device credentials and key derivation for the phone companion.

Pure Python (``hashlib``, ``hmac``, ``secrets``, ``base64``); no sockets.

Pairing, in short (docs/MOBILE.md §6.1 has the full flow and threat model):

1. With *Phone companion* on, the user clicks *Pair phone*. The desktop
   creates a single-use offer: 20 random bytes (160 bits), valid for
   :data:`OFFER_LIFETIME_SECONDS`, shown as a QR code together with the
   desktop's local address and port, or as a typed code (the same secret in
   base32) plus the address.
2. The phone opens a TLS connection authenticated with a key derived from
   the offer (TLS external PSK) and sends a random nonce.
3. Both screens show a 6-digit code derived from the offer secret and the
   phone's nonce. The user confirms on the desktop that the codes match.
   Someone who photographed the QR code and connected first would produce a
   different code, and the real phone's attempt would then fail.
4. The desktop sends a fresh, random long-term device key through the
   encrypted connection. The offer is used up. Later connections use the
   device key; unpairing deletes it on the desktop.

Only standard constructions are used: HKDF (RFC 5869) over HMAC-SHA-256 to
derive separate keys, and TLS for everything on the wire. Secrets never
appear in ``repr`` or logs.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

OFFER_LIFETIME_SECONDS = 120.0
URI_SCHEME = "ankibully"
SECRET_BYTES = 20
"""160 bits: above RFC 9257's 128-bit minimum, and short enough to type (32 characters)."""
DEVICE_KEY_BYTES = 32
CREDENTIAL_VERSION = 1
_INFO_PREFIX = b"anki-bully companion v1 "
_DEVICE_ID = re.compile(r"d\.[A-Za-z0-9_-]{22}")
_UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")


def hkdf_sha256(secret: bytes, info: bytes, length: int = 32, salt: bytes = b"") -> bytes:
    """HKDF-Extract then HKDF-Expand (RFC 5869) with HMAC-SHA-256."""
    prk = hmac.new(salt or bytes(32), secret, hashlib.sha256).digest()
    out, block, counter = b"", b"", 1
    while len(out) < length:
        block = hmac.new(prk, block + info + bytes([counter]), hashlib.sha256).digest()
        out += block
        counter += 1
    return out[:length]


def b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64url(text: str) -> bytes:
    """Strict: only the URL-safe alphabet, no padding."""
    if not re.fullmatch(r"[A-Za-z0-9_-]*", text):
        raise ValueError("not base64url")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except (binascii.Error, ValueError):
        raise ValueError("not base64url") from None


def tls_psk(secret: bytes) -> bytes:
    """The TLS pre-shared key for an offer or device secret (never the secret itself)."""
    return hkdf_sha256(secret, _INFO_PREFIX + b"tls psk")


def offer_id_for(secret: bytes) -> str:
    """The offer's PSK identity, derived from the secret so a typed code is self-contained."""
    return "p." + b64url(hkdf_sha256(secret, _INFO_PREFIX + b"offer id")[:16])


def confirmation_code(offer_secret: bytes, offer_id: str, phone_nonce: str) -> str:
    """Six digits both devices display during pairing, e.g. ``"482 019"``."""
    digest = hkdf_sha256(
        offer_secret, _INFO_PREFIX + b"confirm " + offer_id.encode() + b" " + phone_nonce.encode()
    )
    number = int.from_bytes(digest[:8], "big") % 1_000_000
    return f"{number // 1000:03d} {number % 1000:03d}"


def manual_code(secret: bytes) -> str:
    """The secret as 8 groups of 4 base32 characters, for pairing without a camera."""
    text = base64.b32encode(secret).decode().rstrip("=")
    return "-".join(text[i : i + 4] for i in range(0, len(text), 4))


def secret_from_manual_code(code: str) -> bytes:
    """Accepts the code with or without dashes, spaces or lowercase (the phone's side)."""
    text = "".join(ch for ch in code.upper() if ch not in "- ")
    if len(text) != 32 or not set(text) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"):
        raise ValueError("a pairing code is 32 letters and digits")
    return base64.b32decode(text)


def _quote(text: str) -> str:
    """Percent-encode everything but RFC 3986 unreserved characters (e.g. IPv6 colons)."""
    return "".join(
        ch if ch in _UNRESERVED else "".join(f"%{b:02X}" for b in ch.encode()) for ch in text
    )


@dataclass
class PairingOffer:
    """A single-use invitation, created by the desktop: QR code or typed code."""

    host: str
    port: int
    created_at: float
    secret: bytes = field(default_factory=lambda: secrets.token_bytes(SECRET_BYTES), repr=False)
    used: bool = False

    @property
    def offer_id(self) -> str:
        return offer_id_for(self.secret)

    def expired(self, now: float) -> bool:
        return now - self.created_at > OFFER_LIFETIME_SECONDS

    def remaining(self, now: float) -> float:
        return max(0.0, OFFER_LIFETIME_SECONDS - (now - self.created_at))

    def to_uri(self) -> str:
        """What the QR code holds: ``ankibully://pair?v=1&k=…&h=…&p=…``."""
        query = (("v", "1"), ("k", b64url(self.secret)), ("h", self.host), ("p", str(self.port)))
        return f"{URI_SCHEME}://pair?" + "&".join(f"{k}={_quote(v)}" for k, v in query)

    def manual_code(self) -> str:
        return manual_code(self.secret)

    @property
    def address(self) -> str:
        """Host and port as a person types them (IPv6 in brackets)."""
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"


@dataclass(frozen=True)
class DeviceCredential:
    """The paired phone, as the desktop stores it: a random identifier and key.

    Nothing about the phone (model, name, owner, platform) is stored. The
    identifier is random per pairing, so it can't link the user across
    desktops or profiles.
    """

    device_id: str
    key: bytes = field(repr=False)

    @staticmethod
    def new() -> DeviceCredential:
        return DeviceCredential(
            "d." + b64url(secrets.token_bytes(16)), secrets.token_bytes(DEVICE_KEY_BYTES)
        )

    def to_record(self) -> dict[str, Any]:
        """The stored form (``core/storage.py`` writes it to a restricted file)."""
        return {"v": CREDENTIAL_VERSION, "device": self.device_id, "key": b64url(self.key)}

    @staticmethod
    def from_record(record: Mapping[str, Any]) -> DeviceCredential:
        """Validate a stored record; ``ValueError`` if it isn't exactly one we wrote."""
        if set(record) != {"v", "device", "key"} or record["v"] != CREDENTIAL_VERSION:
            raise ValueError("unsupported credential record")
        device, key = record["device"], record["key"]
        if not isinstance(device, str) or not _DEVICE_ID.fullmatch(device):
            raise ValueError("invalid device identifier")
        if not isinstance(key, str):
            raise ValueError("invalid device key")
        raw = unb64url(key)
        if len(raw) != DEVICE_KEY_BYTES:
            raise ValueError("invalid device key")
        return DeviceCredential(device, raw)


class CredentialStore:
    """The paired phone in memory (one per profile, a Phase 6B decision).

    The integration layer loads it from, and saves it to, the profile's
    credential file. Thread-safety is the caller's: the link guards it with
    its lock.
    """

    def __init__(self, credential: DeviceCredential | None = None) -> None:
        self._credential = credential

    def replace(self, credential: DeviceCredential) -> list[str]:
        """Store the only credential; returns the identifiers it replaced."""
        old = self._credential
        self._credential = credential
        return [old.device_id] if old is not None and old.device_id != credential.device_id else []

    def get(self, device_id: str) -> DeviceCredential | None:
        credential = self._credential
        if credential is None or not hmac.compare_digest(credential.device_id, device_id):
            return None
        return credential

    @property
    def current(self) -> DeviceCredential | None:
        return self._credential

    def ids(self) -> list[str]:
        return [] if self._credential is None else [self._credential.device_id]

    def revoke(self, device_id: str) -> bool:
        if self.get(device_id) is None:
            return False
        self._credential = None
        return True

    def __len__(self) -> int:
        return 0 if self._credential is None else 1


class OfferBook:
    """At most one live offer; it's consumed by the first successful pairing handshake."""

    def __init__(self, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._offer: PairingOffer | None = None

    def create(self, host: str, port: int) -> PairingOffer:
        self._offer = PairingOffer(host, port, self._clock())
        return self._offer

    def peek(self, offer_id: str) -> PairingOffer | None:
        """The live offer with this identifier, for the TLS key lookup; doesn't consume it.

        The PSK identity travels in clear text in the ClientHello, so an
        observer can send a handshake with the right identifier and a wrong
        key. That must not use the offer up; only :meth:`consume`, after a
        successful handshake, does.
        """
        offer = self._offer
        if offer is None or offer.used or not hmac.compare_digest(offer.offer_id, offer_id):
            return None
        if offer.expired(self._clock()):
            self._offer = None
            return None
        return offer

    def consume(self, offer_id: str) -> PairingOffer | None:
        """Mark the offer used after a handshake that proved knowledge of its key."""
        offer = self.peek(offer_id)
        if offer is not None:
            offer.used = True
        return offer

    def current(self) -> PairingOffer | None:
        """The offer being shown, if it's still unused and unexpired."""
        offer = self._offer
        if offer is None or offer.used or offer.expired(self._clock()):
            return None
        return offer

    def live(self) -> bool:
        """An unused, unexpired offer exists (the listener must stay open for it)."""
        return self.current() is not None

    def discard(self) -> None:
        self._offer = None
