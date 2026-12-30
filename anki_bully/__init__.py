"""Anki Bully add-on entry point.

Anki imports this package when it loads add-ons. Everything Anki-specific is
reached through :mod:`anki_bully.integration`; the :mod:`anki_bully.core`
package is pure Python so it can be imported and tested without Anki.

Outside a running Anki instance (tests, linters, tooling) ``aqt`` is either not
installed or ``aqt.mw`` is ``None``, and importing this package has no side
effects.
"""

from __future__ import annotations

__version__ = "0.4.0b1"


def _bootstrap() -> None:
    try:
        from aqt import mw
    except ImportError:  # Not running inside Anki.
        return
    if mw is None:  # aqt is importable but no main window exists (e.g. tooling).
        return

    from .integration.addon import setup

    setup(mw, __name__)


_bootstrap()
