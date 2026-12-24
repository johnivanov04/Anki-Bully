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

Phase 3 adds fakes for ``aqt.utils.tooltip``, the Tools menu (``QMenu`` and
``QAction``), ``QSystemTrayIcon`` and ``PyQt6.QtTextToSpeech``. Their state
can be inspected and their failure modes switched on.
"""

from __future__ import annotations

import copy
import logging
import sys
import types
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Any

import pytest

SHIFT = 0x02000000
"""``Qt.KeyboardModifier.ShiftModifier``."""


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

    def fire_late(self) -> None:
        """Anki's retry: ``mw.progress.timer`` re-schedules a single-shot timer that
        fires while a progress window is open, and ``stop()`` can't cancel that."""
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
        "profile_did_open",
    )

    def __init__(self) -> None:
        self.state_did_change = FakeHook()
        self.reviewer_did_show_question = FakeHook()
        self.reviewer_did_show_answer = FakeHook()
        self.reviewer_did_answer_card = FakeHook()
        self.reviewer_will_end = FakeHook()
        self.profile_will_close = FakeHook()
        self.profile_did_open = FakeHook()
        # Add-on lifecycle (not review hooks, so not in HOOK_NAMES/counts()).
        self.addon_manager_will_install_addon = FakeHook()
        self.addon_manager_did_install_addon = FakeHook()
        self.addons_dialog_will_delete_addons = FakeHook()
        # Card audio began (Phase 5.2B: the voice channel gives way).
        self.av_player_did_begin_playing = FakeHook()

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


class FakeAction:
    def __init__(self, text: str = "", menu: FakeMenu | None = None) -> None:
        self._text = text
        self.menu = menu
        self.enabled = True
        self.checkable = False
        self.checked = False
        self.triggered = FakeSignal()

    def setCheckable(self, checkable: bool) -> None:  # noqa: N802 (Qt API name)
        self.checkable = checkable

    def setChecked(self, checked: bool) -> None:  # noqa: N802 (Qt API name)
        self.checked = checked

    def isChecked(self) -> bool:  # noqa: N802 (Qt API name)
        return self.checked

    def isEnabled(self) -> bool:  # noqa: N802 (Qt API name)
        return self.enabled

    def text(self) -> str:
        return self._text

    def setText(self, text: str) -> None:  # noqa: N802 (Qt API name)
        self._text = text

    def setEnabled(self, enabled: bool) -> None:  # noqa: N802 (Qt API name)
        self.enabled = enabled

    def trigger(self) -> None:
        """What a click does: toggles a checkable item, then ``triggered(checked)``."""
        assert self.enabled, "disabled menu items can't be clicked"
        if self.checkable:
            self.checked = not self.checked
        self.triggered.emit(self.checked)


class FakeMenu:
    def __init__(self, title: str = "", parent: object = None) -> None:
        self.title = title
        self.parent = parent
        self.items: list[FakeAction | None] = []
        self.aboutToShow = FakeSignal()
        self.deleted = False

    def addAction(self, text: str) -> FakeAction:  # noqa: N802 (Qt API name)
        action = FakeAction(text)
        self.items.append(action)
        return action

    def addSeparator(self) -> None:  # noqa: N802 (Qt API name)
        self.items.append(None)

    def addMenu(self, menu: FakeMenu) -> FakeAction:  # noqa: N802 (Qt API name)
        action = FakeAction(menu.title, menu)
        self.items.append(action)
        return action

    def removeAction(self, action: FakeAction) -> None:  # noqa: N802 (Qt API name)
        self.items.remove(action)

    def deleteLater(self) -> None:  # noqa: N802 (Qt API name)
        self.deleted = True

    @property
    def actions(self) -> list[FakeAction]:
        return [a for a in self.items if a is not None]

    def open(self) -> None:
        """What opening the menu does: ``aboutToShow``."""
        self.aboutToShow.emit()

    def action(self, text_prefix: str) -> FakeAction:
        matches = [a for a in self.actions if a.text().startswith(text_prefix)]
        assert len(matches) == 1, f"{text_prefix!r} matches {[a.text() for a in self.actions]}"
        return matches[0]


class FakeTrayIcon:
    """``QSystemTrayIcon``; class attributes control availability."""

    tray_available = True
    supports_messages = True
    fail_on_show_message = False
    instances: list[FakeTrayIcon] = []  # noqa: RUF012 (reset per test by FakeAnki)

    class MessageIcon(Enum):
        NoIcon = 0
        Information = 1

    def __init__(self, icon: object, parent: object) -> None:
        self.visible = False
        self.deleted = False
        self.tooltip = ""
        self.messages: list[tuple[str, str]] = []
        FakeTrayIcon.instances.append(self)

    @classmethod
    def isSystemTrayAvailable(cls) -> bool:  # noqa: N802 (Qt API name)
        return cls.tray_available

    @classmethod
    def supportsMessages(cls) -> bool:  # noqa: N802 (Qt API name)
        return cls.supports_messages

    def setToolTip(self, text: str) -> None:  # noqa: N802 (Qt API name)
        self.tooltip = text

    def isVisible(self) -> bool:  # noqa: N802 (Qt API name)
        return self.visible

    def show(self) -> None:
        self.visible = True

    def hide(self) -> None:
        self.visible = False

    def deleteLater(self) -> None:  # noqa: N802 (Qt API name)
        self.deleted = True

    def showMessage(  # noqa: N802 (Qt API name)
        self, title: str, text: str, icon: object, msecs: int
    ) -> None:
        if FakeTrayIcon.fail_on_show_message:
            raise RuntimeError("notification backend failed")
        assert self.visible, "Qt only shows messages for a visible tray icon"
        self.messages.append((title, text))


class FakeSpeechState(Enum):
    Ready = 0
    Speaking = 1
    Paused = 2
    Error = 3
    Synthesizing = 4


class FakeSpeechErrorReason(Enum):
    NoError = 0
    Initialization = 1


class FakeTextToSpeech:
    """``PyQt6.QtTextToSpeech.QTextToSpeech``.

    ``playing`` is the ground truth: an utterance plays from ``say()`` until
    :meth:`finish` or ``stop()``. Starting another while one plays fails the
    test, whatever the engine reports. With ``reports_state`` (the default)
    the engine emits ``stateChanged`` like Qt's macOS engine under a Cocoa
    event loop; without it, ``state()`` stays ``Ready`` and nothing is
    emitted, as observed headless.
    """

    State = FakeSpeechState
    instances: list[FakeTextToSpeech] = []  # noqa: RUF012 (reset per test by FakeAnki)
    init_state = FakeSpeechState.Ready
    fail_on_init = False
    reports_state = True

    def __init__(self, parent: object = None) -> None:
        if FakeTextToSpeech.fail_on_init:
            raise RuntimeError("no speech plugin")
        self._state = FakeTextToSpeech.init_state
        self.stateChanged = FakeSignal()
        self.volume = 1.0
        self.spoken: list[str] = []
        self.playing = False
        self.stop_calls = 0
        self.deleted = False
        FakeTextToSpeech.instances.append(self)

    def state(self) -> FakeSpeechState:
        return self._state

    def engine(self) -> str:
        return "fake"

    def errorReason(self) -> FakeSpeechErrorReason:  # noqa: N802 (Qt API name)
        return FakeSpeechErrorReason.Initialization

    def setVolume(self, volume: float) -> None:  # noqa: N802 (Qt API name)
        self.volume = volume

    def say(self, text: str) -> None:
        for problem, happened in (
            ("the add-on must not overlap speech", self.playing),
            (
                "system speech must not overlap a recording",
                any(p.playing for p in FakeClipPlayer.instances),
            ),
        ):
            if happened:
                FakeClipPlayer.overlaps.append(problem)
                raise AssertionError(problem)
        self.spoken.append(text)
        self.playing = True
        self._set_state(FakeSpeechState.Speaking)

    def stop(self) -> None:
        self.stop_calls += 1
        if self.playing:
            self.playing = False
            self._set_state(FakeSpeechState.Ready)

    def finish(self) -> None:
        """The utterance finished playing."""
        self.playing = False
        self._set_state(FakeSpeechState.Ready)

    def deleteLater(self) -> None:  # noqa: N802 (Qt API name)
        self.deleted = True

    def _set_state(self, state: FakeSpeechState) -> None:
        if not FakeTextToSpeech.reports_state or state is self._state:
            return
        self._state = state
        self.stateChanged.emit(state)


TEST_ADDONS_ROOT: Path | None = None
"""Set per test by ``tests/conftest.py`` to a temporary folder, so the fake add-ons
folder (and every ``user_files`` folder under it) is never a real one."""


class FakeAddonManager:
    def __init__(self, config: dict[str, Any] | None) -> None:
        assert TEST_ADDONS_ROOT is not None, "tests/conftest.py sets a temporary add-ons folder"
        self.addons_root = TEST_ADDONS_ROOT
        self.config = config
        self.requested_modules: list[str] = []
        self.config_updated_actions: dict[str, Callable[[Any], None]] = {}
        self.config_actions: dict[str, Callable[[], bool | None]] = {}
        self.writes: list[dict[str, Any]] = []

    def getConfig(self, module: str) -> dict[str, Any] | None:  # noqa: N802 (Anki API name)
        self.requested_modules.append(module)
        return self.config

    def addonsFolder(self, module: str | None = None) -> str:  # noqa: N802 (Anki API name)
        folder = self.addons_root if module is None else self.addons_root / module
        return str(folder)

    def get_logger(self, module: str) -> logging.Logger:
        return logging.getLogger(f"test.{module}")

    def setConfigUpdatedAction(  # noqa: N802 (Anki API name)
        self, module: str, fn: Callable[[Any], None]
    ) -> None:
        self.config_updated_actions[module] = fn

    def setConfigAction(  # noqa: N802 (Anki API name)
        self, module: str, fn: Callable[[], bool | None]
    ) -> None:
        self.config_actions[module] = fn

    def writeConfig(self, module: str, conf: dict[str, Any]) -> None:  # noqa: N802 (Anki API name)
        self.writes.append(copy.deepcopy(conf))
        self.config = copy.deepcopy(conf)

    def save_config_in_editor(self, module: str, config: dict[str, Any]) -> None:
        """What Anki does when the user saves the add-on's JSON config editor."""
        self.writeConfig(module, config)
        self.config_updated_actions[module](config)

    def click_config_button(self, module: str) -> bool:
        """Add-ons → Config. Returns ``True`` if Anki would open its JSON editor."""
        action = self.config_actions.get(module)
        return action is None or action() is False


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


class FakeTaskManager:
    """``mw.taskman``: calls posted from other threads run on the next event-loop turn."""

    def __init__(self) -> None:
        self.pending: list[Callable[[], None]] = []

    def run_on_main(self, closure: Callable[[], None]) -> None:
        self.pending.append(closure)

    def run_pending(self) -> int:
        ran = 0
        while self.pending:
            calls, self.pending = self.pending, []
            for call in calls:
                call()
                ran += 1
        return ran


class FakeMainWindow:
    def __init__(self, config: dict[str, Any] | None, timers: FakeTimerFactory) -> None:
        self.addonManager = FakeAddonManager(config)
        self.progress = FakeProgress(timers)
        self.taskman = FakeTaskManager()
        self.state = "deckBrowser"
        self.app = FakeApp(self)
        self.form = types.SimpleNamespace(menuTools=FakeMenu("&Tools"))
        self.pm = types.SimpleNamespace(name="User 1")

    def windowIcon(self) -> object:  # noqa: N802 (Qt API name)
        return object()


@dataclass(frozen=True)
class Tooltip:
    html: str
    period: int
    parent: object


class FakeAnki:
    """A fake ``aqt`` installed into ``sys.modules`` plus a scripted main window."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, config: dict[str, Any] | None) -> None:
        self.clock = FakeClock()
        self.hooks = FakeGuiHooks()
        self.timers = FakeTimerFactory()
        self.mw = FakeMainWindow(config, self.timers)
        self.av_player = FakeAvPlayer()
        self.tooltips: list[Tooltip] = []
        self.tooltip_error: Exception | None = None
        fake_aqt = types.ModuleType("aqt")
        fake_qt = types.ModuleType("aqt.qt")
        fake_sound = types.ModuleType("aqt.sound")
        fake_utils = types.ModuleType("aqt.utils")
        fake_aqt.gui_hooks = self.hooks  # type: ignore[attr-defined]
        fake_qt.Qt = types.SimpleNamespace(  # type: ignore[attr-defined]
            ApplicationState=FakeApplicationState,
            KeyboardModifier=types.SimpleNamespace(ShiftModifier=SHIFT),
        )
        fake_qt.QMenu = FakeMenu  # type: ignore[attr-defined]
        self.modifiers = 0
        fake_qt.QApplication = types.SimpleNamespace(  # type: ignore[attr-defined]
            keyboardModifiers=lambda: self.modifiers
        )
        fake_qt.QSystemTrayIcon = FakeTrayIcon  # type: ignore[attr-defined]
        fake_sound.av_player = self.av_player  # type: ignore[attr-defined]
        fake_utils.tooltip = self._tooltip  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "aqt", fake_aqt)
        monkeypatch.setitem(sys.modules, "aqt.qt", fake_qt)
        monkeypatch.setitem(sys.modules, "aqt.sound", fake_sound)
        monkeypatch.setitem(sys.modules, "aqt.utils", fake_utils)
        # Speech: a fake QtTextToSpeech, reset for every test.
        fake_pyqt = types.ModuleType("PyQt6")
        fake_tts = types.ModuleType("PyQt6.QtTextToSpeech")
        fake_tts.QTextToSpeech = FakeTextToSpeech  # type: ignore[attr-defined]
        monkeypatch.setitem(sys.modules, "PyQt6", fake_pyqt)
        monkeypatch.setitem(sys.modules, "PyQt6.QtTextToSpeech", fake_tts)
        for cls, attrs in (
            (FakeTrayIcon, {"tray_available": True, "supports_messages": True}),
            (FakeTrayIcon, {"fail_on_show_message": False, "instances": []}),
            (FakeTextToSpeech, {"init_state": FakeSpeechState.Ready, "fail_on_init": False}),
            (FakeTextToSpeech, {"reports_state": True}),
            (FakeTextToSpeech, {"instances": []}),
        ):
            for name, value in attrs.items():
                monkeypatch.setattr(cls, name, value)

    def _tooltip(self, msg: str, period: int = 3000, parent: object = None) -> None:
        if self.tooltip_error is not None:
            raise self.tooltip_error
        self.tooltips.append(Tooltip(msg, period, parent))

    # -- Phase 3 helpers ----------------------------------------------------------

    @property
    def bully_menu(self) -> FakeMenu:
        tools: FakeMenu = self.mw.form.menuTools
        menus = [a.menu for a in tools.actions if a.menu is not None]
        assert len(menus) == 1, f"expected one Anki Bully menu, found {len(menus)}"
        return menus[0]

    @property
    def speech(self) -> FakeTextToSpeech:
        assert len(FakeTextToSpeech.instances) >= 1, "no speech engine was created"
        return FakeTextToSpeech.instances[-1]

    @property
    def tray_messages(self) -> list[tuple[str, str]]:
        return [m for icon in FakeTrayIcon.instances for m in icon.messages]

    # -- Time ---------------------------------------------------------------

    def wait(self, seconds: int) -> None:
        """Let time pass with the add-on's 1 s timer ticking, as in real Anki."""
        for _ in range(seconds):
            self.clock.advance(1)
            self.timers.tick()
            self.mw.taskman.run_pending()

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
        """Card audio starts: ``av_player`` sets its player, then fires the hook."""
        self.av_player.current_player = object()
        self.hooks.av_player_did_begin_playing(self.av_player.current_player, object())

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
        self.mw.pm.name = None

    def open_profile(self, name: str) -> None:
        """What Anki does after the profile manager: load the profile, then ``profile_did_open``."""
        self.mw.pm.name = name
        self.mw.state = "deckBrowser"
        self.hooks.profile_did_open()

    def switch_profile(self, name: str) -> None:
        self.close_profile()
        self.open_profile(name)


# -- Phase 5.2B: natural-voice playback ---------------------------------------------------------


class FakeClipPlayer:
    """Stands in for ``QtClipPlayer`` (``QMediaPlayer``): ``playing`` is the ground truth.

    Starting a clip while one plays, or while system speech plays (``tts``), fails the test.
    The add-on treats exceptions from ``play()`` as playback failures, so an overlap is
    also recorded in ``overlaps``, which ``tests/conftest.py`` checks after every test.
    """

    instances: list[FakeClipPlayer] = []  # noqa: RUF012 (reset by make_player_factory)
    overlaps: list[str] = []  # noqa: RUF012 (reset per test by tests/conftest.py)

    def __init__(
        self,
        on_finished: Callable[[], None],
        on_error: Callable[[str], None],
        tts: Callable[[], bool] = lambda: False,
    ) -> None:
        self._on_finished = on_finished
        self._on_error = on_error
        self._tts = tts
        self.played: list[tuple[Path, float]] = []
        self.playing: Path | None = None
        self.stops = 0
        self.shut_down = False
        self.fail_play: Exception | None = None
        FakeClipPlayer.instances.append(self)

    def play(self, path: Path, volume: float) -> None:
        for problem, happened in (
            ("played after shutdown", self.shut_down),
            ("the add-on must not overlap recordings", self.playing is not None),
            ("a recording must not overlap system speech", self._tts()),
        ):
            if happened:
                FakeClipPlayer.overlaps.append(problem)
                raise AssertionError(problem)
        if self.fail_play is not None:
            raise self.fail_play
        self.played.append((path, volume))
        self.playing = path

    def stop(self) -> None:
        self.stops += 1
        self.playing = None

    def shutdown(self) -> None:
        self.shut_down = True
        self.playing = None

    # Test controls --------------------------------------------------------------------------

    def finish(self) -> None:
        """The clip played to its end (``EndOfMedia``)."""
        assert self.playing is not None
        self.playing = None
        self._on_finished()

    def error(self, kind: str = "FormatError") -> None:
        """The backend couldn't decode or play it (unsupported codec, corrupted)."""
        self._on_error(kind)


def make_player_factory(
    tts: Callable[[], bool] = lambda: False, *, unavailable: bool = False
) -> Callable[[Callable[[], None], Callable[[str], None]], FakeClipPlayer]:
    FakeClipPlayer.instances = []

    def factory(on_finished: Callable[[], None], on_error: Callable[[str], None]) -> FakeClipPlayer:
        if unavailable:
            raise ImportError("No module named 'PyQt6.QtMultimedia'")
        return FakeClipPlayer(on_finished, on_error, tts)

    return factory


def make_channel(
    system: Any,
    folder: Path | None = None,
    *,
    timers: FakeTimerFactory | None = None,
    clock: Callable[[], float] | None = None,
    voice_type: Any = None,
    player_unavailable: bool = False,
) -> Any:
    """A ``VoiceChannel`` around ``system`` (a ``QtSpeaker``) with fake playback."""
    from anki_bully.core.voice import VoiceType
    from anki_bully.integration.voice import VoiceChannel

    timer_factory = timers or FakeTimerFactory()

    def tts_playing() -> bool:
        engines = FakeTextToSpeech.instances
        return bool(engines) and engines[-1].playing

    return VoiceChannel(
        system=system,
        folder=folder,
        logger=logging.getLogger("test.voice"),
        start_timer=timer_factory,
        player_factory=make_player_factory(tts_playing, unavailable=player_unavailable),
        voice_type=voice_type or VoiceType.SYSTEM,
        clock=clock or FakeClock(),
    )
