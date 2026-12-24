"""TLS with external PSKs through the stdlib, including inside Anki's patched ``ssl``."""

import secrets
import socket
import ssl
import threading
from collections.abc import Iterator

import pytest
from companion_link import tls

pytestmark = pytest.mark.skipif(
    not getattr(ssl, "HAS_PSK", False) or not hasattr(ssl.SSLContext, "set_psk_server_callback"),
    reason="ssl PSK callbacks need Python 3.13+ (the version Anki bundles)",
)

KEY = secrets.token_bytes(32)


def handshake(client: ssl.SSLContext, key_for_server: bytes = KEY) -> str:
    """Real TCP handshake on loopback; returns 'version cipher' or raises SSLError."""
    server_ctx = tls.server_context(lambda ident: key_for_server if ident == "d.test" else None)
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        result: dict[str, object] = {}

        def serve() -> None:
            conn, _ = listener.accept()
            conn.settimeout(5)
            try:
                with server_ctx.wrap_socket(conn, server_side=True) as s:
                    s.recv(1)
            except (ssl.SSLError, OSError) as e:
                result["server_error"] = e

        thread = threading.Thread(target=serve)
        thread.start()
        try:
            with (
                socket.create_connection(("127.0.0.1", port), timeout=5) as raw,
                client.wrap_socket(raw, server_hostname=tls.SERVER_NAME) as s,
            ):
                s.sendall(b"x")
                version, cipher = s.version(), s.cipher()
                assert cipher is not None
                return f"{version} {cipher[0]}"
        finally:
            thread.join(5)


def set_version(ctx: ssl.SSLContext, attribute: str, version: ssl.TLSVersion) -> None:
    """Test-only: set a version limit through the C-level descriptor.

    The ``ssl.py`` property setters recurse once ``ssl.SSLContext`` has been
    replaced (as in Anki), so these tests, which also run in Anki's
    environment, go around them. The add-on itself never sets properties.
    """
    base = tls.stdlib_context_class().__mro__[1]  # _ssl._SSLContext
    getattr(base, attribute).__set__(ctx, version)


def client(key: bytes = KEY, *, tls12_ciphers: str | None = None) -> ssl.SSLContext:
    ctx = tls.client_context("d.test", key)
    if tls12_ciphers is not None:
        set_version(ctx, "maximum_version", ssl.TLSVersion.TLSv1_2)
        ctx.set_ciphers(tls12_ciphers)
    return ctx


def test_tls13_psk_without_any_certificate() -> None:
    assert handshake(client()).startswith("TLSv1.3 ")


def test_tls12_only_with_the_forward_secret_psk_suite() -> None:
    assert handshake(client(tls12_ciphers="ECDHE-PSK-CHACHA20-POLY1305")) == (
        "TLSv1.2 ECDHE-PSK-CHACHA20-POLY1305"
    )
    with pytest.raises(ssl.SSLError):  # plain PSK: no forward secrecy, refused
        handshake(client(tls12_ciphers="PSK-AES128-GCM-SHA256:PSK-CHACHA20-POLY1305"))
    with pytest.raises(ssl.SSLError):  # certificate suites: the server has no certificate
        handshake(client(tls12_ciphers="ECDHE-RSA-AES128-GCM-SHA256"))


def test_a_wrong_key_or_unknown_identity_fails_the_handshake() -> None:
    with pytest.raises(ssl.SSLError):
        handshake(client(secrets.token_bytes(32)))
    with pytest.raises(ssl.SSLError):
        handshake(client(), key_for_server=secrets.token_bytes(32))
    other = tls.client_context("d.someone-else", KEY)
    with pytest.raises(ssl.SSLError):
        handshake(other)


def test_the_client_offers_only_the_forward_secret_tls13_mode() -> None:
    """Parse our own ClientHello: psk_key_exchange_modes must be [psk_dhe_ke] with a key share."""
    ctx = tls.client_context("d.test", KEY)
    set_version(ctx, "minimum_version", ssl.TLSVersion.TLSv1_3)
    out = ssl.MemoryBIO()
    obj = ctx.wrap_bio(ssl.MemoryBIO(), out, server_side=False, server_hostname=tls.SERVER_NAME)
    with pytest.raises(ssl.SSLWantReadError):
        obj.do_handshake()
    hello = out.read()
    p = 5 + 4 + 2 + 32
    p += 1 + hello[p]
    p += 2 + int.from_bytes(hello[p : p + 2], "big")
    p += 1 + hello[p]
    end = p + 2 + int.from_bytes(hello[p : p + 2], "big")
    p += 2
    extensions = {}
    while p < end:
        kind, length = int.from_bytes(hello[p : p + 2], "big"), int.from_bytes(hello[p + 2 : p + 4])
        extensions[kind] = hello[p + 4 : p + 4 + length]
        p += 4 + length
    assert list(extensions[0x002D][1:]) == [1]  # psk_dhe_ke only
    assert 0x0033 in extensions
    assert 0x0029 in extensions


@pytest.fixture
def anki_patched_ssl() -> Iterator[str]:
    """Patch ``ssl`` the way Anki does when ``aqt`` is imported (both supported versions)."""
    try:
        import truststore  # type: ignore[import-not-found,unused-ignore]
    except ImportError:
        try:
            from pip._vendor import truststore  # type: ignore[import-not-found,no-redef,unused-ignore]
        except ImportError:
            pytest.skip("truststore isn't installed (it is in Anki's environment)")
    truststore.inject_into_ssl()
    try:
        yield "truststore"
    finally:
        truststore.extract_from_ssl()  # test only: the add-on must never do this


def test_inside_ankis_patched_ssl(anki_patched_ssl: str) -> None:
    assert ssl.SSLContext.__module__ != "ssl"
    assert tls.stdlib_context_class().__module__ == "ssl"
    assert tls.self_test() == "TLSv1.3"
    # The naive route fails the way it does in Anki, which is why tls.py avoids it:
    naive = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with pytest.raises(RecursionError):
        tls.stdlib_context_class()(ssl.PROTOCOL_TLS_SERVER).minimum_version = ssl.TLSVersion.TLSv1_3
    assert type(naive) is ssl.SSLContext


def test_stdlib_setter_recursion_is_reproduced_without_truststore(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Any replacement of ssl.SSLContext breaks the stdlib's property setters."""
    original = ssl.SSLContext

    class Replacement(original):  # type: ignore[valid-type,misc]
        pass

    monkeypatch.setattr(ssl, "SSLContext", Replacement)
    with pytest.raises(RecursionError):
        original(ssl.PROTOCOL_TLS_SERVER).verify_mode = ssl.CERT_NONE
    assert tls.stdlib_context_class() is original
    assert tls.self_test() == "TLSv1.3"
