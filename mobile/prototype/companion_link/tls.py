"""TLS with an external pre-shared key, using only Python's ``ssl`` module.

Why these details matter inside Anki (measured on Anki 25.7.5 and 26.9.4):

* Importing ``aqt`` replaces ``ssl.SSLContext`` with truststore's class
  (25.7.5 through ``pip_system_certs``, 26.9.4 by calling
  ``truststore.inject_into_ssl()``), so Anki's sync can use the system
  certificate store. A PSK server built from the replaced class fails every
  handshake with ``UNSUPPORTED_PROTOCOL``.
* After the replacement, the stdlib class's own property setters
  (``minimum_version``, ``maximum_version``, ``options``, ``verify_mode``)
  recurse forever, because ``ssl.py`` looks up the module-level name
  ``SSLContext`` that now points at truststore's subclass.

So the desktop takes the original stdlib class from the MRO (no private
attributes), sets no properties, and configures it only through methods.
It must never undo the injection (``truststore.extract_from_ssl()``):
that would change Anki's own sync connections.

Accepted key exchanges, both forward secret and both AEAD:

* TLS 1.3 PSK with (EC)DHE (``psk_dhe_ke``): OpenSSL's default; its client
  offers only this mode.
* TLS 1.2 ``ECDHE-PSK-CHACHA20-POLY1305`` (RFC 7905): the PSK suite Android's
  platform TLS documents (API 24+). Plain-PSK TLS 1.2 suites (no forward
  secrecy) and every certificate suite are refused; the server has no
  certificate at all.
"""

import ssl
from collections.abc import Callable

TLS12_CIPHERS = "ECDHE-PSK-CHACHA20-POLY1305"
HANDSHAKE_TIMEOUT_SECONDS = 5.0


class TlsUnavailableError(Exception):
    """This Python can't do TLS with external PSKs; the companion stays off."""


def stdlib_context_class() -> type[ssl.SSLContext]:
    """The ``ssl`` module's own ``SSLContext``, even after truststore replaced it."""
    if not getattr(ssl, "HAS_PSK", False) or not hasattr(ssl.SSLContext, "set_psk_server_callback"):
        raise TlsUnavailableError("TLS-PSK needs Python 3.13+ built with PSK support")
    for cls in ssl.SSLContext.__mro__:
        if cls.__module__ == "ssl" and cls.__name__ == "SSLContext":
            return cls
    raise TlsUnavailableError("the ssl module's SSLContext is not in the MRO")


def server_context(lookup: Callable[[str], bytes | None]) -> ssl.SSLContext:
    """A server context that authenticates clients only by PSK identity and key.

    ``lookup(identity)`` returns the PSK for a known identity, or ``None``.
    Unknown identities get an empty key, which makes the handshake fail.
    """
    ctx = stdlib_context_class()(ssl.PROTOCOL_TLS_SERVER)
    ctx.set_ciphers(TLS12_CIPHERS)  # TLS 1.2 list only; TLS 1.3 suites are unaffected

    def callback(identity: str | None) -> bytes:
        if not identity or len(identity) > 64:
            return b""
        try:
            return lookup(identity) or b""
        except Exception:  # a lookup bug must fail the handshake, not crash the thread
            return b""

    ctx.set_psk_server_callback(callback)
    return ctx


SERVER_NAME = "anki-bully.invalid"
"""Passed as ``server_hostname``; never resolved. With a PSK there is no certificate to check."""


def client_context(identity: str, key: bytes) -> ssl.SSLContext:
    """A client context for the simulated phone; like the server, it sets no properties."""
    ctx = stdlib_context_class()(ssl.PROTOCOL_TLS_CLIENT)
    ctx.set_psk_client_callback(lambda hint: (identity, key))
    return ctx


def self_test() -> str:
    """Handshake in memory with a throwaway key; returns the negotiated version.

    Run when the user turns the feature on, so a Python or OpenSSL that can't
    do this reports "unavailable" instead of failing later. The client side
    uses only methods too, so it also works inside Anki.
    """
    import secrets

    key = secrets.token_bytes(32)
    server = server_context(lambda ident: key if ident == "self-test" else None)
    client = client_context("self-test", key)
    bios = [ssl.MemoryBIO() for _ in range(4)]
    c = client.wrap_bio(bios[0], bios[1], server_side=False, server_hostname=SERVER_NAME)
    s = server.wrap_bio(bios[2], bios[3], server_side=True)
    done: set[str] = set()
    for _ in range(8):
        for name, obj in (("c", c), ("s", s)):
            if name not in done:
                try:
                    obj.do_handshake()
                    done.add(name)
                except ssl.SSLWantReadError:
                    pass
        bios[2].write(bios[1].read())
        bios[0].write(bios[3].read())
        if len(done) == 2:
            return c.version() or "unknown"
    raise TlsUnavailableError("self-test handshake did not complete")
