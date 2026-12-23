"""Qt implementations of the intervention delivery channels.

- **In-app:** Anki's own ``aqt.utils.tooltip``. It is a ``Qt.ToolTip``
  window that never takes keyboard focus, closes when clicked, is a
  singleton (a new one replaces the old, so notices can't stack) and is what
  Anki itself shows during reviews. Message text is HTML-escaped because the
  tooltip renders rich text.
- **System notifications (experimental, off by default):**
  ``QSystemTrayIcon.showMessage``. It needs a tray icon, so one is shown in
  the menu bar/system tray from the first notification until the session
  ends. On macOS, Qt 6.9 to 6.11 deliver it through the deprecated
  ``NSUserNotificationCenter``, which hasn't been verified to display on
  current macOS releases.
- **Speech:** Qt's ``QTextToSpeech``, bundled with Anki's PyQt6 but not
  re-exported by ``aqt.qt``, so it's imported from ``PyQt6`` directly and
  treated as unavailable if that fails. It runs on the platform's local
  engine (AVSpeechSynthesizer on macOS, SAPI/WinRT on Windows,
  speech-dispatcher on Linux), never a cloud service. ``say()`` is
  asynchronous and the text is passed as data: no shell, no subprocess.

  **Playback state.** Engines report it asynchronously. Measured on macOS
  (Qt 6.11, darwin engine, Cocoa event loop): ``say()`` returns while
  ``state()`` is still ``Ready``; ``stateChanged(Speaking)`` arrives a few
  milliseconds later on a later event-loop turn, and ``stateChanged(Ready)``
  when the utterance ends. Without a Cocoa run loop (offscreen/headless) the
  callbacks never arrive at all, and other engines may differ. So the
  speaker counts as busy from ``say()`` until the engine reports completion
  (``Ready`` after ``Speaking``) **or** a conservative length estimate
  (:func:`estimate_speech_seconds`) runs out, whichever comes first. A
  message is never started while busy. If the estimate ran out without a
  confirmed end, the previous utterance is explicitly stopped before the
  next starts (Phase 4), so overlap never depends on the estimate being
  right, and AVSpeechSynthesizer never queues a stale utterance behind it.

Nothing here forces Anki to the foreground or calls ``activateWindow()``.
"""

from __future__ import annotations

import html
import logging
import sys
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from .interventions import NOTIFICATION_TITLE

if TYPE_CHECKING:
    from aqt.main import AnkiQt

SYSTEM_NOTIFICATION_MS = 10_000
NOTICE_DURATION_MS = 3500

SPEECH_WORDS_PER_SECOND = 2.0
"""Deliberately slow (120 wpm; macOS speaks ~3 words/s), so estimates err long."""
SPEECH_MIN_SECONDS = 2.0
SPEECH_MAX_SECONDS = 60.0
SPEECH_STUCK_GRACE_SECONDS = 15.0
"""An engine still claiming "Speaking" this long after the estimate is treated as stuck."""
_BUSY_STATES = frozenset({"Speaking", "Synthesizing", "Paused"})


def estimate_speech_seconds(text: str) -> float:
    """Upper-bound guess of how long ``text`` takes to speak, used when the
    engine doesn't report completion."""
    words = len(text.split())
    return min(SPEECH_MAX_SECONDS, max(SPEECH_MIN_SECONDS, 1.0 + words / SPEECH_WORDS_PER_SECOND))


def notification_body(text: str, platform: str = sys.platform) -> str:
    """Message text for an OS notification.

    On Linux, Qt hands it to the desktop's notification server, and most of
    them render a subset of HTML in the body (links, images). Escaping keeps a
    custom message that happens to contain markup from being interpreted. Other
    platforms show plain text, where escaping would show the entities.
    """
    return html.escape(text, quote=False) if platform.startswith("linux") else text


def show_tooltip(parent: Any, text: str, duration_ms: int) -> None:
    """Show a non-modal, non-focusing notice over ``parent`` (normally Anki's main window)."""
    from aqt.utils import tooltip

    tooltip(
        f"<b>{html.escape(NOTIFICATION_TITLE)}</b><br>{html.escape(text)}",
        period=duration_ms,
        parent=parent,
    )


class TrayNotifier:
    """OS notifications through a temporary system tray / menu bar icon."""

    def __init__(self, mw: AnkiQt, logger: logging.Logger) -> None:
        self._mw = mw
        self._logger = logger
        self._icon: Any = None
        self._reported_unavailable = False

    def available(self) -> bool:
        from aqt.qt import QSystemTrayIcon

        ok = bool(QSystemTrayIcon.isSystemTrayAvailable() and QSystemTrayIcon.supportsMessages())
        if not ok and not self._reported_unavailable:
            self._reported_unavailable = True
            self._logger.info(
                "System notifications are unavailable on this system; "
                "messages will be shown in Anki instead."
            )
        return ok

    def notify(self, title: str, text: str) -> bool:
        from aqt.qt import QSystemTrayIcon

        if self._icon is None:
            icon = QSystemTrayIcon(self._mw.windowIcon(), self._mw)
            icon.setToolTip(NOTIFICATION_TITLE)
            self._icon = icon
        if not self._icon.isVisible():
            self._icon.show()
        self._icon.showMessage(
            title,
            notification_body(text),
            QSystemTrayIcon.MessageIcon.Information,
            SYSTEM_NOTIFICATION_MS,
        )
        return True

    def hide(self) -> None:
        if self._icon is not None:
            self._icon.hide()

    def shutdown(self) -> None:
        icon, self._icon = self._icon, None
        if icon is not None:
            icon.hide()
            icon.deleteLater()


class QtSpeaker:
    """Local text-to-speech through one ``QTextToSpeech`` engine, never overlapping.

    One instance is shared by live interventions and the settings dialog's
    voice preview (see :mod:`.addon`), so the two can't talk over each other.
    Each utterance carries a ``tag`` so the dialog can stop its own preview
    without cutting off a live intervention.
    """

    def __init__(
        self,
        parent: Any,
        volume: float,
        logger: logging.Logger,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._parent = parent
        self.volume = volume
        """Default volume (0-1) for utterances that don't pass their own."""
        self._logger = logger
        self._clock = clock
        self._engine: Any = None
        self._unavailable_reason: str | None = None
        self._busy_until: float | None = None
        """Estimated end of the current utterance; ``None`` once its end is confirmed."""
        self._started = False
        self._tag: str | None = None

    @property
    def unavailable_reason(self) -> str | None:
        """Why speech can't be used, once that's known (``None`` if it's fine so far)."""
        return self._unavailable_reason

    def prepare(self) -> None:
        self._ensure_engine()

    def is_speaking(self) -> bool:
        engine = self._engine
        if engine is None:
            return False
        now = self._clock()
        if _state_name(engine.state()) in _BUSY_STATES:
            # Trust the engine, unless it has claimed to be speaking for far
            # longer than any message could take (a stuck engine).
            return self._busy_until is None or now < self._busy_until + SPEECH_STUCK_GRACE_SECONDS
        return self._busy_until is not None and now < self._busy_until

    def speak(self, text: str, *, volume: float | None = None, tag: str = "intervention") -> bool:
        """Start speaking without blocking. ``False`` if busy or unavailable."""
        engine = self._ensure_engine()
        if engine is None or self.is_speaking():
            return False
        if self._busy_until is not None or _state_name(engine.state()) in _BUSY_STATES:
            # The previous utterance's end was never confirmed: its estimate ran
            # out (or the engine looks stuck). Stop it explicitly rather than
            # assume it finished, so the next one can't overlap or queue behind it.
            engine.stop()
            self._logger.debug("Speech end not confirmed; stopped it before the next message.")
        engine.setVolume(self.volume if volume is None else volume)
        self._started = False
        self._busy_until = self._clock() + estimate_speech_seconds(text)
        self._tag = tag
        engine.say(text)
        return True

    def stop(self, tag: str | None = None) -> None:
        """Stop speaking. With ``tag``, only if the current utterance has that tag."""
        if tag is not None and tag != self._tag:
            return
        self._busy_until = None
        self._started = False
        self._tag = None
        if self._engine is not None:
            self._engine.stop()

    def stop_unconfirmed(self) -> None:
        """Stop an utterance whose end was never confirmed (before a recording plays).

        Its estimate has run out, but the engine never reported the end, so it
        may still be audible. Does nothing while it's still busy or once it ended.
        """
        engine = self._engine
        if engine is None or self._busy_until is None or self.is_speaking():
            return
        self._busy_until = None
        self._started = False
        self._tag = None
        engine.stop()
        self._logger.debug("Speech end not confirmed; stopped it before a recording.")

    def shutdown(self) -> None:
        engine, self._engine = self._engine, None
        self._unavailable_reason = None  # may be retried later
        self._busy_until = None
        self._started = False
        self._tag = None
        if engine is not None:
            engine.stop()
            engine.deleteLater()

    def _on_state_changed(self, state: object) -> None:
        """Qt's completion signal: ``Ready`` after ``Speaking`` confirms the end."""
        name = _state_name(state)
        if name in ("Speaking", "Synthesizing"):
            self._started = True
        elif name in ("Ready", "Error") and self._started:
            self._started = False
            self._busy_until = None
            self._tag = None

    def _ensure_engine(self) -> Any:
        if self._engine is not None or self._unavailable_reason is not None:
            return self._engine
        try:
            # Not re-exported by aqt.qt. Anki 25.07+ is PyQt6-only.
            from PyQt6.QtTextToSpeech import QTextToSpeech
        except ImportError:
            return self._give_up("Qt's text-to-speech module isn't available")
        try:
            engine = QTextToSpeech(self._parent)
        except Exception as exc:
            return self._give_up(f"the speech engine failed to load ({type(exc).__name__})")
        if engine.state() == QTextToSpeech.State.Error:
            error_reason = getattr(engine, "errorReason", None)  # Qt 6.6+
            reason = getattr(error_reason(), "name", "unknown") if error_reason else "unknown"
            engine.deleteLater()
            return self._give_up(f"the speech engine reported an error ({reason})")
        engine.setVolume(self.volume)
        engine.stateChanged.connect(self._on_state_changed)
        self._engine = engine
        self._logger.info("Speech engine ready (%s).", engine.engine())
        return engine

    def _give_up(self, reason: str) -> None:
        self._unavailable_reason = reason
        self._logger.warning("Voice unavailable: %s.", reason)


def _state_name(state: object) -> str:
    return str(getattr(state, "name", ""))
