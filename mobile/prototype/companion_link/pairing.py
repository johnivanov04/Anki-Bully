"""Pairing offers, credentials and key derivation (prototype).

Pairing, in short (see docs/MOBILE.md for the full flow and threat model):

1. The user turns on the phone companion and clicks "Pair a phone". The
   desktop creates a single-use offer: 20 random bytes (160 bits), valid
   for 2 minutes, shown as a QR code together with the desktop's local
   address and port, or as a typed code (the same secret in base32).
2. The phone scans it and opens a TLS connection authenticated with a key
   derived from the offer (TLS external PSK). It sends a random nonce.
3. Both screens show a 6-digit code derived from the offer secret and the
   phone's nonce. The user confirms on the desktop that the codes match.
   Someone who photographed the QR code and connected first would produce a
   different code (different nonce) and the real phone's attempt would fail.
4. The desktop then sends a fresh, random long-term device key through the
   encrypted connection. The offer is used up. Later connections use the
   device key; revoking the device deletes it on the desktop.

Only standard constructions are used: HKDF (RFC 5869) over HMAC-SHA-256 to
derive separate keys, and TLS for everything on the wire.
"""

import base64
import hashlib
import hmac
import secrets
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass, field

OFFER_LIFETIME_SECONDS = 120.0
URI_SCHEME = "ankibully"
_INFO_PREFIX = b"anki-bully companion v1 "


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
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def tls_psk(secret: bytes) -> bytes:
    """The TLS pre-shared key for an offer or device secret (never the secret itself)."""
    return hkdf_sha256(secret, _INFO_PREFIX + b"tls psk")


def confirmation_code(offer_secret: bytes, offer_id: str, phone_nonce: str) -> str:
    """Six digits both devices display during pairing, e.g. ``"482 019"``."""
    digest = hkdf_sha256(
        offer_secret, _INFO_PREFIX + b"confirm " + offer_id.encode() + b" " + phone_nonce.encode()
    )
    number = int.from_bytes(digest[:8], "big") % 1_000_000
    return f"{number // 1000:03d} {number % 1000:03d}"


SECRET_BYTES = 20
"""160 bits: above RFC 9257's 128-bit minimum, and short enough to type (32 characters)."""


def offer_id_for(secret: bytes) -> str:
    """The offer's PSK identity, derived from the secret so a typed code is self-contained."""
    return "p." + b64url(hkdf_sha256(secret, _INFO_PREFIX + b"offer id")[:16])


def manual_code(secret: bytes) -> str:
    """The secret as 8 groups of 4 base32 characters, for pairing without a camera."""
    text = base64.b32encode(secret).decode().rstrip("=")
    return "-".join(text[i : i + 4] for i in range(0, len(text), 4))


def secret_from_manual_code(code: str) -> bytes:
    """Accepts the code with or without dashes, spaces or lowercase."""
    text = "".join(ch for ch in code.upper() if ch not in "- ")
    if len(text) != 32 or not set(text) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"):
        raise ValueError("a pairing code is 32 letters and digits")
    return base64.b32decode(text)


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

    def to_uri(self) -> str:
        query = urllib.parse.urlencode(
            {"v": "1", "k": b64url(self.secret), "h": self.host, "p": str(self.port)}
        )
        return f"{URI_SCHEME}://pair?{query}"

    def manual_code(self) -> str:
        return manual_code(self.secret)


@dataclass(frozen=True)
class PairingTicket:
    """What the phone learns by scanning the QR code (or from a typed code and address)."""

    host: str
    port: int
    secret: bytes

    @property
    def offer_id(self) -> str:
        return offer_id_for(self.secret)


def parse_pairing_uri(uri: str) -> PairingTicket:
    parsed = urllib.parse.urlsplit(uri)
    if parsed.scheme != URI_SCHEME or parsed.netloc != "pair":
        raise ValueError("not an Anki Bully pairing code")
    query = dict(urllib.parse.parse_qsl(parsed.query, strict_parsing=True))
    if query.get("v") != "1" or set(query) != {"v", "k", "h", "p"}:
        raise ValueError("unsupported pairing code")
    secret = unb64url(query["k"])
    port = int(query["p"])
    if len(secret) != SECRET_BYTES or not 1 <= port <= 65535 or not query["h"]:
        raise ValueError("invalid pairing code")
    return PairingTicket(query["h"], port, secret)


@dataclass(frozen=True)
class DeviceCredential:
    """A paired phone, as the desktop stores it: a random identifier and key.

    Nothing about the phone (model, name, owner, platform) is stored. The
    identifier is random per pairing, so it can't link the user across
    desktops or profiles.
    """

    device_id: str
    key: bytes = field(repr=False)

    @staticmethod
    def new() -> "DeviceCredential":
        return DeviceCredential("d." + b64url(secrets.token_bytes(16)), secrets.token_bytes(32))


class CredentialStore:
    """In-memory stand-in for the per-profile credential file (production: core/storage).

    One paired phone per profile (Phase 6B decision): :meth:`replace` drops
    any previous phone when a new one is paired.
    """

    def __init__(self) -> None:
        self._devices: dict[str, DeviceCredential] = {}

    def add(self, credential: DeviceCredential) -> None:
        self._devices[credential.device_id] = credential

    def replace(self, credential: DeviceCredential) -> list[str]:
        """Store the only credential; returns the identifiers it replaced."""
        replaced = list(self._devices)
        self._devices = {credential.device_id: credential}
        return replaced

    def ids(self) -> list[str]:
        return list(self._devices)

    def get(self, device_id: str) -> DeviceCredential | None:
        return self._devices.get(device_id)

    def revoke(self, device_id: str) -> bool:
        return self._devices.pop(device_id, None) is not None

    def __len__(self) -> int:
        return len(self._devices)


class OfferBook:
    """At most one live offer; it's consumed by the first successful pairing handshake."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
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
        if offer is None or offer.used or offer.offer_id != offer_id:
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

    def live(self) -> bool:
        """An unused, unexpired offer exists (the listener must stay open for it)."""
        offer = self._offer
        return offer is not None and not offer.used and not offer.expired(self._clock())

    def discard(self) -> None:
        self._offer = None
