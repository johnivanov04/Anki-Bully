import json
import struct

import pytest
from companion_link import protocol
from companion_link.pairing import (
    OFFER_LIFETIME_SECONDS,
    SECRET_BYTES,
    CredentialStore,
    DeviceCredential,
    OfferBook,
    confirmation_code,
    hkdf_sha256,
    offer_id_for,
    parse_pairing_uri,
    secret_from_manual_code,
    tls_psk,
)
from companion_link.protocol import DESKTOP_MESSAGES, PHONE_MESSAGES, ProtocolError

SESSION = "0123456789abcdef0123456789abcdef"


def body(**fields: object) -> bytes:
    return json.dumps(fields).encode()


# -- Protocol ----------------------------------------------------------------------


def test_a_valid_distraction_round_trips() -> None:
    frame = protocol.encode("distraction", PHONE_MESSAGES, seq=3, age_ms=1500, session=SESSION)
    (length,) = struct.unpack(">H", frame[:2])
    msg = protocol.decode_body(frame[2 : 2 + length], PHONE_MESSAGES)
    assert (msg.type, msg["seq"], msg["age_ms"]) == ("distraction", 3, 1500)


@pytest.mark.parametrize(
    "extra",
    [
        {"app": "Instagram"},  # the schema itself can't carry app names...
        {"url": "https://example.com"},  # ...or URLs...
        {"note": "anything"},  # ...or any other free text
    ],
)
def test_unknown_fields_are_rejected(extra: dict[str, str]) -> None:
    with pytest.raises(ProtocolError):
        protocol.decode_body(
            body(t="distraction", seq=1, age_ms=0, session=SESSION, **extra), PHONE_MESSAGES
        )


@pytest.mark.parametrize(
    "fields",
    [
        {"t": "distraction", "seq": 0, "age_ms": 0, "session": SESSION},  # seq starts at 1
        {"t": "distraction", "seq": True, "age_ms": 0, "session": SESSION},  # bool isn't int
        {"t": "distraction", "seq": 1, "age_ms": -5, "session": SESSION},
        {"t": "distraction", "seq": 1, "age_ms": 1.5, "session": SESSION},
        {"t": "distraction", "seq": 1, "age_ms": 0, "session": "X" * 32},
        {"t": "distraction", "seq": 1, "age_ms": 0},  # missing session
        {"t": "status", "seq": 1, "monitoring": "active", "reason": "system"},
        {"t": "status", "seq": 1, "monitoring": "unavailable"},
        {"t": "status", "seq": 1, "monitoring": "unavailable", "reason": "because"},
        {"t": "hello", "v": 1, "epoch": SESSION, "caps": ["phone_use", "phone_use"]},
        {"t": "hello", "v": 1, "epoch": SESSION, "caps": ["app_names"]},
        {"t": "status", "seq": 1, "monitoring": "dormant", "reason": "screen_off"},
        {"t": "status", "seq": 1, "monitoring": "asleep"},
        {"t": "teleport"},
        ["not", "an", "object"],
    ],
)
def test_invalid_messages_are_rejected(fields: object) -> None:
    with pytest.raises(ProtocolError):
        protocol.decode_body(json.dumps(fields).encode(), PHONE_MESSAGES)


@pytest.mark.parametrize(
    ("fields", "ok"),
    [
        ({"state": "studying", "session": SESSION, "lease": 45}, True),
        ({"state": "break", "session": SESSION, "lease": 45}, True),
        ({"state": "idle", "lease": 0}, True),
        ({"state": "studying", "session": SESSION, "lease": 0}, False),  # a lease must run
        ({"state": "idle", "lease": 45}, False),  # idle never grants a lease
        ({"state": "idle", "session": SESSION, "lease": 0}, False),
        ({"state": "studying", "lease": 45}, False),  # no session token
        ({"state": "studying", "session": SESSION, "lease": 601}, False),  # over the maximum
        ({"state": "studying", "session": SESSION}, False),  # lease is required
    ],
)
def test_study_frames_carry_a_bounded_lease(fields: dict[str, object], ok: bool) -> None:
    if ok:
        assert protocol.encode("study", DESKTOP_MESSAGES, **fields)
    else:
        with pytest.raises(ProtocolError):
            protocol.encode("study", DESKTOP_MESSAGES, **fields)


def test_desktop_messages_are_checked_before_sending() -> None:
    with pytest.raises(ProtocolError):
        protocol.encode("study", DESKTOP_MESSAGES, state="idle", session=SESSION)
    with pytest.raises(ProtocolError):
        protocol.encode("study", DESKTOP_MESSAGES, state="studying")


def test_nan_oversize_and_bad_utf8_are_rejected() -> None:
    with pytest.raises(ProtocolError):
        protocol.decode_body(b'{"t":"distraction","seq":1,"age_ms":NaN}', PHONE_MESSAGES)
    with pytest.raises(ProtocolError):
        protocol.decode_body(b"\xff\xfe", PHONE_MESSAGES)
    with pytest.raises(ProtocolError):
        protocol.decode_body(b" " * (protocol.MAX_FRAME + 1), PHONE_MESSAGES)
    with pytest.raises(ProtocolError):
        protocol.FrameReader().feed(struct.pack(">H", protocol.MAX_FRAME + 1))


def test_frames_are_reassembled_from_any_split() -> None:
    a = protocol.encode("hb", PHONE_MESSAGES)
    b = protocol.encode("unpair", PHONE_MESSAGES, seq=9)
    stream = a + b
    reader = protocol.FrameReader()
    frames = [f for i in range(len(stream)) for f in reader.feed(stream[i : i + 1])]
    assert [protocol.decode_body(f, PHONE_MESSAGES).type for f in frames] == ["hb", "unpair"]


# -- Pairing -----------------------------------------------------------------------


def test_hkdf_matches_rfc_5869_test_case_1() -> None:
    okm = hkdf_sha256(
        bytes([0x0B] * 22), bytes(range(0xF0, 0xFA)), length=42, salt=bytes(range(0x0D))
    )
    assert okm.hex() == (
        "3cb25f25faacd57a90434f64d0362f2a2d2d0a90cf1a5a4c5db02d56ecc4c5bf34007208d5b887185865"
    )


def test_offer_uri_round_trips_and_the_psk_is_not_the_secret() -> None:
    offer = OfferBook(lambda: 0.0).create("192.168.1.20", 50123)
    ticket = parse_pairing_uri(offer.to_uri())
    assert (ticket.host, ticket.port, ticket.offer_id, ticket.secret) == (
        "192.168.1.20",
        50123,
        offer.offer_id,
        offer.secret,
    )
    assert tls_psk(offer.secret) != offer.secret
    assert len(tls_psk(offer.secret)) == 32
    assert offer.secret.hex() not in repr(offer)
    assert len(offer.secret) == SECRET_BYTES
    assert "id=" not in offer.to_uri()  # the offer id is derived from the secret
    assert offer.offer_id == offer_id_for(offer.secret)
    assert offer.offer_id.startswith("p.")


def test_the_manual_code_carries_the_same_secret() -> None:
    offer = OfferBook(lambda: 0.0).create("192.168.1.20", 50123)
    code = offer.manual_code()
    assert len(code.split("-")) == 8
    assert secret_from_manual_code(code) == offer.secret
    # Forgiving about case, spaces and dashes; characters outside base32 are refused.
    assert secret_from_manual_code(code.lower().replace("-", " ")) == offer.secret
    with pytest.raises(ValueError):  # noqa: PT011
        secret_from_manual_code(code[:-1])
    with pytest.raises(ValueError):  # noqa: PT011
        secret_from_manual_code(code[:-1] + ("0" if code[-1] != "0" else "1"))


def test_one_phone_per_profile() -> None:
    store = CredentialStore()
    first, second = DeviceCredential.new(), DeviceCredential.new()
    assert store.replace(first) == []
    assert store.replace(second) == [first.device_id]
    assert store.ids() == [second.device_id]
    assert store.get(first.device_id) is None


@pytest.mark.parametrize(
    "uri",
    [
        "https://pair?v=1",
        "ankibully://pair?v=2&k=" + "A" * 27 + "&h=h&p=1",
        "ankibully://pair?v=1&k=AAAA&h=h&p=1",  # secret too short
        "ankibully://pair?v=1&k=" + "A" * 43 + "&h=h&p=1",  # 32 bytes: the old format
        "ankibully://pair?v=1&k=" + "A" * 27 + "&h=h&p=70000",
        "ankibully://pair?v=1&k=" + "A" * 27 + "&h=h&p=1&extra=1",
        "ankibully://pair?v=1&id=p.x&k=" + "A" * 27 + "&h=h&p=1",  # ids are no longer sent
    ],
)
def test_bad_pairing_codes_are_rejected(uri: str) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - any ValueError subclass is fine here
        parse_pairing_uri(uri)


def test_the_confirmation_code_depends_on_the_phones_nonce() -> None:
    secret, offer = b"k" * 32, "p.abc"
    a = confirmation_code(secret, offer, "0" * 32)
    assert a == confirmation_code(secret, offer, "0" * 32)
    assert a != confirmation_code(secret, offer, "1" * 32)
    assert len(a) == 7
    assert a[3] == " "
    assert a.replace(" ", "").isdigit()


def test_an_offer_is_single_use_and_expires() -> None:
    now = [0.0]
    book = OfferBook(lambda: now[0])
    offer = book.create("127.0.0.1", 1)
    assert book.peek(offer.offer_id) is offer
    assert book.peek(offer.offer_id) is offer  # a failed handshake doesn't use it up
    assert book.consume(offer.offer_id) is offer
    assert book.consume(offer.offer_id) is None
    expiring = book.create("127.0.0.1", 1)
    now[0] = OFFER_LIFETIME_SECONDS + 1
    assert book.peek(expiring.offer_id) is None
    assert book.peek("p.someone-else") is None


def test_only_an_unused_unexpired_offer_keeps_the_listener_open() -> None:
    now = [0.0]
    book = OfferBook(lambda: now[0])
    assert not book.live()
    offer = book.create("127.0.0.1", 1)
    assert book.live()
    book.consume(offer.offer_id)
    assert not book.live()
    book.create("127.0.0.1", 1)
    now[0] = OFFER_LIFETIME_SECONDS + 1
    assert not book.live()
