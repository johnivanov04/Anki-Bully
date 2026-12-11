"""Isolation guard for launching a real Anki headless from a test driver.

A second Anki process normally *contacts the first one*: it sends a message
(``"raise"``, or a file to import) over a local socket named by
``AnkiApp.KEY`` and then exits. Anki 26.x lets ``ANKI_SINGLE_INSTANCE_KEY``
override that key; Anki 25.07 does not, which is how a headless 25.7.5 run
once raised the user's own Anki window. This guard makes a test Anki unable
to reach any other instance, on every supported version:

1. the base folder must be a throwaway folder this tool created (marked with
   :data:`MARKER`) and never inside a real Anki data folder;
2. a unique, random instance key is set, both in the environment and on
   ``AnkiApp.KEY`` directly (25.07 reads only the class attribute), so
   nobody else is listening on it and the user's Anki can't reach the test;
3. ``AnkiApp.sendMsg`` is replaced by a function that never sends, so even
   if another Anki were listening on the same key, the test instance would
   never message it; it simply becomes a first instance on its own key.

If Anki's internals don't look as expected, :func:`isolate` raises
:class:`IsolationError` and the driver must not start Anki.
"""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path
from typing import Any

MARKER = ".anki-bully-test-base"
KEY_PREFIX = "anki-bully-test-"


class IsolationError(RuntimeError):
    pass


def real_anki_folders() -> list[Path]:
    """Where Anki keeps real profiles on each platform (never usable as a test base).

    Includes the folder named by ``ANKI_BASE`` (Anki's own override) and the
    Linux ``XDG_DATA_HOME`` location, so a relocated real folder is refused too.
    """
    home = Path.home()
    folders = [
        home / "Library" / "Application Support" / "Anki2",
        home / ".local" / "share" / "Anki2",
    ]
    if appdata := os.environ.get("APPDATA"):
        folders.append(Path(appdata) / "Anki2")
    if xdg := os.environ.get("XDG_DATA_HOME"):
        folders.append(Path(xdg) / "Anki2")
    if anki_base := os.environ.get("ANKI_BASE"):
        folders.append(Path(anki_base))
    return folders


def prepare_base(base: Path) -> Path:
    """Create (or reuse) a throwaway base folder, refusing anything that could be real."""
    base = base.expanduser().resolve()
    for real in real_anki_folders():
        real = real.resolve()
        if base == real or real in base.parents or base in real.parents:
            raise IsolationError(f"{base} overlaps a real Anki data folder ({real})")
    if base.exists() and any(base.iterdir()) and not (base / MARKER).exists():
        raise IsolationError(f"{base} exists and wasn't created by this tool")
    base.mkdir(parents=True, exist_ok=True)
    (base / MARKER).write_text("Throwaway Anki base folder for Anki Bully tests.\n")
    return base


def _never_send(self: Any, txt: str) -> bool:
    """Replacement for ``AnkiApp.sendMsg``: never contact another instance."""
    return False


def isolate(aqt_module: Any) -> str:
    """Patch ``aqt.AnkiApp`` so this process can't reach any other Anki. Returns the key."""
    app_cls = getattr(aqt_module, "AnkiApp", None)
    if app_cls is None or not all(
        hasattr(app_cls, name) for name in ("KEY", "sendMsg", "secondInstance")
    ):
        raise IsolationError("this Anki has no recognisable single-instance support")
    key = f"{KEY_PREFIX}{uuid.uuid4().hex}"
    os.environ["ANKI_SINGLE_INSTANCE_KEY"] = key
    # Offscreen, QtWebEngine's GPU process intermittently loses its context and can
    # crash Anki's own web views (seen with Qt 6.9 and 6.11 on macOS). Software
    # rendering avoids that; it only affects this test instance.
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
    app_cls.KEY = key
    app_cls.sendMsg = _never_send
    if key != app_cls.KEY or app_cls.sendMsg is not _never_send:
        raise IsolationError("couldn't patch Anki's single-instance messaging")
    return key


def anki_argv(base: Path) -> list[str]:
    """Arguments that point Anki at the throwaway base (``-b``), never the real one."""
    return ["anki", "-b", str(base)]


def isolate_or_exit(aqt_module: Any, base: Path) -> tuple[str, Path]:
    """For drivers: isolate, or print why not and exit without starting Anki."""
    try:
        prepared = prepare_base(base)
        key = isolate(aqt_module)
    except IsolationError as exc:
        print(f"[isolation] NOT starting Anki: {exc}", flush=True)
        sys.exit(3)
    print(f"[isolation] ok: unique instance key, messaging disabled, base {prepared}", flush=True)
    return key, prepared
