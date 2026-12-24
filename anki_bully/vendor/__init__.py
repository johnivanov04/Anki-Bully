"""Third-party code bundled with the add-on, unmodified.

``qrcodegen.py``: QR Code generator library (Python) 1.8.0 by Project Nayuki,
MIT License (the notice is at the top of the file, kept intact).

- Source: https://www.nayuki.io/page/qr-code-generator-library
  (https://github.com/nayuki/QR-Code-generator, ``python/qrcodegen.py``)
- Taken from the PyPI wheel ``qrcodegen-1.8.0-py3-none-any.whl``
  (SHA-256 ``06bf87021bc351f1c6e722ac67db8a059c4fe27bbfbca39ed7a9a2364abdd7a6``,
  matching PyPI's published hash).
- File SHA-256: ``b089855caf16185c61421ea4927c1b213cf9468940d71fa8ab11ef83662dcc84``
  (checked by ``tests/test_packaging.py`` and ``tools/package_addon.py``).
- Standard library only (``collections``, ``itertools``, ``re``, ``typing``); no network,
  files or native code. Used only to draw the pairing QR code (Phase 6C).

Never edit the vendored file: replace it with a newer upstream release and update the
hashes above, in the packaging tool and in the test together.
"""
