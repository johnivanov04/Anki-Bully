"""Test doubles for Anki, Qt timers and time.

``FakeAnki`` mimics the order in which real Anki (verified against 26.9.4
and the 25.07 sources) fires the hooks this add-on uses:

- Entering review: ``mw.state`` becomes ``"review"``, the reviewer shows the
  first question (``reviewer_did_show_question``), then ``state_did_change``.
- Leaving review (to anything except ``review``/``resetRequired``):
  ``reviewer_will_end`` fires during cleanup, then ``state_did_change``.
- Closing a profile (switching profile or quitting): ``profile_will_close``.
- Switching to another application: ``QGuiApplication.applicationStateChanged``
  fires and ``applicationState()`` stops being ``ApplicationActive``;
  ``activeWindow()`` becomes ``None``. Opening one of Anki's own dialogs only
  changes ``activeWindow()``.
- Progress dialogs: Anki's repeating ``progress.timer`` silently skips ticks.
"""

from __future__ import annotations

import logging
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Any

import pytest


class FakeClock:
    """Manually advanced monotonic clock."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        assert seconds >= 0, "monotonic clocks never go backwards"
        self.now += seconds


@dataclass(frozen=True)
class FakeCard:
    id: int


class FakeTimer:
    def __init__(self, interval_ms: int, callback: Callable[[], None]) -> None:
        self.interval_ms = interval_ms
        self.callback = callback
        self.stopped = False
        self.deleted = False

    def stop(self) -> None:
        self.stopped = True

    def deleteLater(self) -> None:  # noqa: N802 (Qt API name)
        self.deleted = True

    def fire(self) -> None:
        assert not self.stopped, "a stopped QTimer never fires"
        self.callback()


class FakeTimerFactory:
    def __init__(self) -> None:
        self.timers: list[FakeTimer] = []

    def __call__(self, interval_ms: int, callback: Callable[[], None]) -> FakeTimer:
        timer = FakeTimer(interval_ms, callback)
        self.timers.append(timer)
        return timer

    @property
    def running(self) -> list[FakeTimer]:
        return [t for t in self.timers if not t.stopped]

    def tick(self) -> None:
        for timer in self.running:
            timer.fire()


class FakeHook:
    """Mirrors aqt hook objects: append/remove/count, callable to fire."""

    def __init__(self) -> None:
        self._callbacks: list[Callable[..., None]] = []

    def append(self, callback: Callable[..., None]) -> None:
        self._callbacks.append(callback)

    def remove(self, callback: Callable[..., None]) -> None:
        if callback in self._callbacks:
            self._callbacks.remove(callback)

    def count(self) -> int:
        return len(self._callbacks)

    def __call__(self, *args: Any) -> None:
        for callback in list(self._callbacks):
            callback(*args)


class FakeGuiHooks:
    HOOK_NAMES = (
        "state_did_change",
        "reviewer_did_show_question",
        "reviewer_did_show_answer",
        "reviewer_did_answer_card",
        "reviewer_will_end",
        "profile_will_close",
    )

    def __init__(self) -> None:
        self.state_did_change = FakeHook()
        self.reviewer_did_show_question = FakeHook()
        self.reviewer_did_show_answer = FakeHook()
        self.reviewer_did_answer_card = FakeHook()
        self.reviewer_will_end = FakeHook()
        self.profile_will_close = FakeHook()

    def counts(self) -> dict[str, int]:
        return {name: getattr(self, name).count() for name in self.HOOK_NAMES}


class FakeSignal:
    """Mirrors a PyQt bound signal: connect/disconnect/emit."""

    def __init__(self) -> None:
        self.slots: list[Callable[..., None]] = []

    def connect(self, slot: Callable[..., None]) -> None:
        self.slots.append(slot)

    def disconnect(self, slot: Callable[..., None]) -> None:
        if slot not in self.slots:
            raise TypeError("disconnect() failed between signal and slot")
        self.slots.remove(slot)

    def emit(self, *args: Any) -> None:
        for slot in list(self.slots):
            slot(*args)


class FakeApplicationState(Enum):
    ApplicationSuspended = 0
    ApplicationHidden = 1
    ApplicationInactive = 2
    ApplicationActive = 4


class FakeApp:
    def __init__(self, main_window: object) -> None:
        self.applicationStateChanged = FakeSignal()
        self.state = FakeApplicationState.ApplicationActive
        self.active_window: object | None = main_window

    def applicationState(self) -> FakeApplicationState:  # noqa: N802 (Qt API name)
        return self.state

    def activeWindow(self) -> object | None:  # noqa: N802 (Qt API name)
        return self.active_window


class FakeAvPlayer:
    def __init__(self) -> None:
        self.current_player: object | None = None


class FakeAddonManager:
    def __init__(self, config: dict[str, Any] | None) -> None:
        self.config = config
        self.requested_modules: list[str] = []
        self.config_updated_actions: dict[str, Callable[[Any], None]] = {}

    def getConfig(self, module: str) -> dict[str, Any] | None:  # noqa: N802 (Anki API name)
        self.requested_modules.append(module)
        return self.config

    def get_logger(self, module: str) -> logging.Logger:
        return logging.getLogger(f"test.{module}")

    def setConfigUpdatedAction(  # noqa: N802 (Anki API name)
        self, module: str, fn: Callable[[Any], None]
    ) -> None:
        self.config_updated_actions[module] = fn

    def save_config_in_editor(self, module: str, config: dict[str, Any]) -> None:
        """What Anki does when the user saves the add-on's config dialog."""
        self.config = config
        self.config_updated_actions[module](config)


class FakeProgress:
    def __init__(self, timers: FakeTimerFactory) -> None:
        self._timers = timers
        self.calls: list[tuple[int, bool, bool, object]] = []

    def timer(
        self,
        ms: int,
        func: Callable[[], None],
        repeat: bool,
        requiresCollection: bool = True,  # noqa: N803 (Anki API name)
        *,
        parent: object = None,
    ) -> FakeTimer:
        self.calls.append((ms, repeat, requiresCollection, parent))
        return self._timers(ms, func)


class FakeMainWindow:
    def __init__(self, config: dict[str, Any] | None, timers: FakeTimerFactory) -> None:
        self.addonManager = FakeAddonManager(config)
        self.progress = FakeProgress(timers)
        self.state = "deckBrowser"
        self.app = FakeApp(self)


class FakeAnki:
    """A fake ``aqt`` installed into ``sys.modules`` plus a scripted main window."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, config: dict[str, Any] | None) -> None:
        self.clock = FakeClock()
        self.hooks = FakeGuiHooks()
        self.timers = FakeTimerFactory()
        self.mw = FakeMainWindow(config, self.timers)
        self.av_player = FakeAvPlayer()
        fake_aqt = types.ModuleType("aqt")
        fake_qt = types.ModuleType("aqt.qt")
        fake_sound = types.ModuleType("aqt.sound")
        fake_aqt.gui_hooks = self.hooks  # type: ignore[attr-defined]
        fake_qt.Qt = types.SimpleNamespace(  # type: ignore[attr-defined]
            ApplicationState=FakeApplicationState
        )
        fake_sound.av_player = self.av_player  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "aqt", fake_aqt)
        monkeypatch.setitem(sys.modules, "aqt.qt", fake_qt)
        monkeypatch.setitem(sys.modules, "aqt.sound", fake_sound)

    # -- Time ---------------------------------------------------------------

    def wait(self, seconds: int) -> None:
        """Let time pass with the add-on's 1 s timer ticking, as in real Anki."""
        for _ in range(seconds):
            self.clock.advance(1)
            self.timers.tick()

    def busy(self, seconds: float) -> None:
        """A progress dialog: time passes but Anki skips the add-on's ticks."""
        self.clock.advance(seconds)

    # -- Application focus, dialogs, audio --------------------------------------

    def switch_away(self) -> None:
        self.mw.app.state = FakeApplicationState.ApplicationInactive
        self.mw.app.active_window = None
        self.mw.app.applicationStateChanged.emit(self.mw.app.state)

    def come_back(self) -> None:
        self.mw.app.state = FakeApplicationState.ApplicationActive
        self.mw.app.active_window = self.mw
        self.mw.app.applicationStateChanged.emit(self.mw.app.state)

    def open_dialog(self) -> None:
        self.mw.app.active_window = object()  # e.g. the browser or card editor

    def close_dialog(self) -> None:
        self.mw.app.active_window = self.mw

    def start_audio(self) -> None:
        self.av_player.current_player = object()

    def stop_audio(self) -> None:
        self.av_player.current_player = None

    # -- Reviewer -------------------------------------------------------------

    def move_to_state(self, new_state: str, *, first_card: FakeCard | None = None) -> None:
        old_state = self.mw.state
        if old_state == "review" and new_state not in ("review", "resetRequired"):
            self.hooks.reviewer_will_end()
        self.mw.state = new_state
        if new_state == "review" and first_card is not None:
            self.hooks.reviewer_did_show_question(first_card)
        self.hooks.state_did_change(new_state, old_state)

    def show_question(self, card: FakeCard) -> None:
        self.hooks.reviewer_did_show_question(card)

    def show_answer(self, card: FakeCard) -> None:
        self.hooks.reviewer_did_show_answer(card)

    def answer(self, card: FakeCard, ease: int = 3) -> None:
        self.hooks.reviewer_did_answer_card(object(), card, ease)

    def close_profile(self) -> None:
        self.hooks.profile_will_close()
        self.move_to_state("profileManager")
