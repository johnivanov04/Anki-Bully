"""Wires the add-on into a running Anki instance.

``aqt`` is imported for type checking at module level and at runtime only
inside functions that run in Anki. The main window is passed in by the entry
point, which keeps this module importable (and testable with fakes) outside
Anki.

Repeated initialization is safe: :func:`setup` first tears down anything a
previous call installed, so hooks, signal connections, timers, the menu and
the settings window are never registered twice.

Two layers of state:

- **Installed once per setup:** the Tools → Anki Bully menu, the Add-ons
  "Config" button action, the shared speech engine and tray icon (used by
  live interventions *and* the settings previews, so they can't overlap),
  and the single settings window.
- **Rebuilt when tracking settings change:** the session tracker and
  controller (hooks, signal, poll timer). Saving settings that don't affect
  tracking (personality, alerts, cooldown, ...) swaps the intervention
  dispatcher into the running controller instead, so the review session and
  detection timers continue (:func:`apply_config`).

The adaptive timing history and the break timer live here, at module level,
so they survive review sessions and config changes within a profile. Both
are cleared when the profile closes (switching profiles or quitting) and
when the add-on is disabled. Neither is ever written to disk.
"""

from __future__ import annotations

import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from ..core.adaptive import AdaptiveSettings, AdaptiveThresholds, TimingHistory
from ..core.breaks import BreakTimer
from ..core.config import AddonConfig, parse_config, requires_tracking_restart
from ..core.interventions import InterventionEngine, InterventionMemory
from ..core.messages import MessagePicker, Personality
from ..core.session import Clock, EndReason, ReviewSessionTracker
from .delivery import NOTICE_DURATION_MS, QtSpeaker, TrayNotifier, show_tooltip
from .interventions import InterventionDispatcher
from .menu import AddonMenu, MenuActions
from .previews import PreviewService
from .session_controller import ReviewSessionController, TimerHandle

if TYPE_CHECKING:
    from aqt.main import AnkiQt


class SettingsWindowLike(Protocol):
    """What this module needs from the settings window (see :mod:`.settings_dialog`)."""

    @property
    def is_open(self) -> bool: ...

    def show(self) -> None: ...

    def bring_to_front(self) -> None: ...

    def close(self) -> None: ...

    def config_changed_externally(self) -> None: ...


@dataclass(frozen=True)
class SettingsHooks:
    """What the settings window gets from this module."""

    load_config: Callable[[], dict[str, Any] | None]
    save_config: Callable[[dict[str, Any]], None]
    make_previews: Callable[[Any], PreviewService]
    """Builds the preview service; the argument is the widget notices appear over."""
    on_closed: Callable[[], None]
    logger: logging.Logger


WindowFactory = Callable[[Any, SettingsHooks], SettingsWindowLike]


def _default_window_factory(parent: Any, hooks: SettingsHooks) -> SettingsWindowLike:
    from .settings_dialog import SettingsWindow  # needs real Qt; imported only in Anki

    window: SettingsWindowLike = SettingsWindow(parent, hooks)
    return window


@dataclass(frozen=True)
class _Context:
    mw: AnkiQt
    module: str
    logger: logging.Logger
    clock: Clock


_context: _Context | None = None
_active_config: AddonConfig | None = None
_controller: ReviewSessionController | None = None
_menu: AddonMenu | None = None
_speaker: QtSpeaker | None = None
_tray: TrayNotifier | None = None
_settings_window: SettingsWindowLike | None = None
_window_factory: WindowFactory = _default_window_factory
_disconnect_app_signal: Callable[[], None] | None = None
_next_session_id = 1
"""Keeps session numbers unique in the log across reconfiguration."""
_history = TimingHistory()
"""Adaptive timing history for the current profile (in memory only)."""
_breaks = BreakTimer()
"""Intentional break in progress, if any (in memory only)."""
_intervention_memory = InterventionMemory()
"""Cooldown timestamp and session escalation counts (in memory only).

Kept across reconfiguration so saving the config mid-review neither resets the
cooldown nor the escalation count. Reset on profile close and when the add-on
or its interventions are disabled.
"""


def setup(mw: AnkiQt, module: str, *, clock: Clock = time.monotonic) -> AddonConfig:
    """Load configuration, install the menu and (re)install review session tracking.

    ``clock`` exists for tests; Anki always uses the monotonic default.
    """
    global _context, _speaker, _tray, _menu
    teardown()
    logger = mw.addonManager.get_logger(module)
    _context = _Context(mw, module, logger, clock)
    config = _load_config(mw.addonManager.getConfig(module), logger)
    _speaker = QtSpeaker(mw, config.voice_volume, logger, clock)
    _tray = TrayNotifier(mw, logger)
    _install(config)
    mw.addonManager.setConfigUpdatedAction(module, _on_config_updated)
    # Add-ons → Config opens the settings window; Shift-click keeps Anki's JSON editor.
    mw.addonManager.setConfigAction(module, _on_config_button)
    menu = AddonMenu(
        mw,
        MenuActions(
            open_settings=open_settings,
            is_enabled=is_enabled,
            set_enabled=set_enabled,
            start_break=start_break,
            end_break=end_break,
            break_remaining=break_remaining,
        ),
    )
    menu.install()
    _menu = menu
    logger.info("Anki Bully loaded (enabled=%s).", config.enabled)
    return config


def teardown(reason: EndReason = EndReason.RECONFIGURED) -> None:
    """Remove everything :func:`setup` installed. Safe to call repeatedly.

    Keeps the adaptive history, any break and the intervention memory (they
    are per profile, not per installation).
    """
    global _menu, _speaker, _tray, _active_config, _context
    _close_settings_window()
    _teardown_tracking(reason)
    menu, _menu = _menu, None
    if menu is not None:
        menu.remove()
    speaker, _speaker = _speaker, None
    if speaker is not None:
        speaker.shutdown()
    tray, _tray = _tray, None
    if tray is not None:
        tray.shutdown()
    _active_config = None
    _context = None


def _teardown_tracking(reason: EndReason) -> None:
    """Remove hooks and the signal connection; end any session; stop the timer and speech."""
    global _controller, _disconnect_app_signal, _next_session_id
    controller, _controller = _controller, None
    disconnect, _disconnect_app_signal = _disconnect_app_signal, None
    if disconnect is not None:
        disconnect()
    if controller is None:
        return
    controller.shutdown(reason)
    _next_session_id = controller.tracker.next_session_id
    _unregister_hooks(controller)


# -- Public actions (menu, settings window) -----------------------------------------


def is_enabled() -> bool:
    return _active_config is not None and _active_config.enabled


def start_break(seconds: float) -> None:
    if _controller is not None:
        _controller.start_break(seconds)


def end_break() -> None:
    if _controller is not None:
        _controller.end_break()


def break_remaining() -> float | None:
    return _controller.break_remaining() if _controller is not None else None


def current_raw_config() -> dict[str, Any] | None:
    """The stored config as Anki reports it (defaults merged with the user's values)."""
    if _context is None:
        return None
    raw: dict[str, Any] | None = _context.mw.addonManager.getConfig(_context.module)
    return raw


def save_config(raw: dict[str, Any]) -> None:
    """Store a validated config through Anki and apply it (used by the settings window)."""
    if _context is None:
        raise RuntimeError("Anki Bully isn't set up")
    _context.mw.addonManager.writeConfig(_context.module, raw)
    apply_config(raw, from_settings_window=True)


def set_enabled(enabled: bool) -> None:
    """Menu toggle: store the master switch, keeping every other key as it is."""
    raw = dict(current_raw_config() or {})
    if raw.get("enabled") is enabled:
        return
    raw["enabled"] = enabled
    if _context is None:
        return
    _context.mw.addonManager.writeConfig(_context.module, raw)
    apply_config(raw)


def open_settings() -> None:
    """Show the settings window, or bring the one already open to the front."""
    global _settings_window
    if _context is None:
        return
    window = _settings_window
    if window is not None and window.is_open:
        window.bring_to_front()  # the user asked for it; never done unprompted
        return
    hooks = SettingsHooks(
        load_config=current_raw_config,
        save_config=save_config,
        make_previews=_make_previews,
        on_closed=_on_settings_closed,
        logger=_context.logger,
    )
    _settings_window = _window_factory(_context.mw, hooks)
    _settings_window.show()


def settings_window() -> SettingsWindowLike | None:
    return _settings_window


def active_controller() -> ReviewSessionController | None:
    """The currently installed controller, if tracking is enabled."""
    return _controller


def timing_history() -> TimingHistory:
    """The current profile's in-memory adaptive timing history."""
    return _history


def break_timer() -> BreakTimer:
    """The in-memory break state."""
    return _breaks


def intervention_memory() -> InterventionMemory:
    """The in-memory intervention state (cooldown, session counts)."""
    return _intervention_memory


def _load_config(raw: dict[str, Any] | None, logger: logging.Logger) -> AddonConfig:
    result = parse_config(raw)
    for warning in result.warnings:
        logger.warning(warning)
    return result.config


def _install(config: AddonConfig) -> None:
    global _controller, _disconnect_app_signal, _active_config
    assert _context is not None
    mw, logger, clock = _context.mw, _context.logger, _context.clock
    _teardown_tracking(EndReason.RECONFIGURED)
    _active_config = config
    if _speaker is not None:
        _speaker.volume = config.voice_volume
    if not config.enabled:
        _history.clear()  # nothing tracks profile changes while disabled
        _breaks.end()
        _intervention_memory.reset()
        logger.info("Review session tracking disabled by configuration.")
        return

    app = mw.app

    def start_timer(interval_ms: int, callback: Callable[[], None]) -> TimerHandle:
        # Anki's own timer helper: runs on the Qt event loop (never blocks the UI),
        # skips ticks while a progress dialog is open or no collection is loaded,
        # and is parented to the main window so it can't outlive it.
        timer: TimerHandle = mw.progress.timer(interval_ms, callback, True, True, parent=mw)
        return timer

    def in_anki_dialog() -> bool:
        # Another of Anki's own windows (browser, editor, deck options, ...) is
        # active. activeWindow() is None when Anki isn't the active application.
        window = app.activeWindow()
        return window is not None and window is not mw

    tracker = ReviewSessionTracker(
        config.inactivity_threshold_seconds,
        clock,
        first_session_id=_next_session_id,
        adaptive=AdaptiveThresholds(_history, AdaptiveSettings(enabled=config.adaptive_inactivity)),
        focus_grace_seconds=config.focus_loss_grace_seconds,
        report_focus_loss=config.focus_loss_detection,
    )

    def show_notice(text: str) -> None:
        show_tooltip(mw, text, NOTICE_DURATION_MS)

    controller = ReviewSessionController(
        tracker,
        current_state=lambda: str(mw.state),
        start_timer=start_timer,
        logger=logger,
        is_app_active=_app_is_active,
        in_anki_dialog=in_anki_dialog,
        audio_playing=_card_audio_playing,
        breaks=_breaks,
        interventions=_build_interventions(config),
        show_notice=show_notice,
    )
    _register_hooks(controller)
    app.applicationStateChanged.connect(controller.on_app_state_changed)

    def disconnect() -> None:
        # TypeError: already disconnected; RuntimeError: the app is being destroyed.
        with contextlib.suppress(TypeError, RuntimeError):
            app.applicationStateChanged.disconnect(controller.on_app_state_changed)

    _controller = controller
    _disconnect_app_signal = disconnect
    logger.info(
        "Review session tracking active (fixed inactivity threshold %g s, adaptive=%s, "
        "focus-loss detection=%s, grace %g s).",
        config.inactivity_threshold_seconds,
        config.adaptive_inactivity,
        config.focus_loss_detection,
        config.focus_loss_grace_seconds,
    )
    controller.resume_if_reviewing()


def _app_is_active() -> bool:
    """Is Anki the active application? Nothing about other applications is read."""
    from aqt.qt import Qt

    assert _context is not None
    state = _context.mw.app.applicationState()
    return bool(state == Qt.ApplicationState.ApplicationActive)


def _card_audio_playing() -> bool:
    from aqt.sound import av_player

    return av_player.current_player is not None


def _build_interventions(config: AddonConfig) -> InterventionDispatcher | None:
    assert _context is not None
    mw, logger, clock = _context.mw, _context.logger, _context.clock
    if not config.interventions_enabled:
        _intervention_memory.reset()
        logger.info("Interventions disabled by configuration (detection only).")
        return None
    settings = config.intervention_settings()
    engine = InterventionEngine(
        settings,
        MessagePicker(config.personality, config.custom_messages),
        clock,
        _intervention_memory,
    )
    logger.info(
        "Interventions active (personality=%s, cooldown %g s, escalation=%s, reminders=%s, "
        "in-app=%s, system notifications=%s, voice=%s, %d custom message(s)).",
        config.personality,
        settings.cooldown_seconds,
        settings.escalation,
        (
            f"every {settings.reminder_interval_seconds:g} s"
            if settings.persistent_reminders
            else "off"
        ),
        settings.visual,
        settings.system_notifications,
        settings.voice,
        config.custom_messages.total,
    )
    if config.personality is Personality.RUTHLESS:
        logger.info("Ruthless personality selected: messages contain profanity.")

    def show_in_app(text: str, duration_ms: int) -> None:
        show_tooltip(mw, text, duration_ms)

    return InterventionDispatcher(
        engine,
        logger=logger,
        clock=clock,
        show_in_app=show_in_app,
        system_notifier=_tray if settings.system_notifications else None,
        speaker=_speaker if settings.voice else None,
        is_app_active=_app_is_active,
        audio_playing=_card_audio_playing,
    )


def _on_config_updated(raw: dict[str, Any] | None) -> None:
    """Anki's JSON config editor saved (or Restore Defaults there)."""
    apply_config(raw)


def apply_config(raw: dict[str, Any] | None, *, from_settings_window: bool = False) -> None:
    """Apply a stored config with as little disruption as possible.

    - Unchanged: nothing happens (no session restart, no detector reset).
    - Only intervention/alert settings changed: the dispatcher is replaced
      in the running controller; the session, detection timers, break,
      cooldown and escalation all continue.
    - Tracking settings changed (or enabling/disabling): tracking is
      reinstalled. A session in progress ends as ``reconfigured`` and a new
      one starts, keeping the cooldown and escalation (Phase 3.1 carry-over).

    An open settings window is told when the change came from elsewhere.
    """
    if _context is None:
        return
    logger = _context.logger
    config = _load_config(raw, logger)
    old = _active_config
    if config == old:
        logger.info("Configuration saved without changes.")
    elif old is not None and _controller is not None and not requires_tracking_restart(old, config):
        _set_active_config(config)
        _controller.replace_interventions(_build_interventions(config))
        logger.info("Configuration updated; applied without restarting the review session.")
    else:
        logger.info("Configuration updated (enabled=%s).", config.enabled)
        _install(config)
    window = _settings_window
    if not from_settings_window and window is not None and window.is_open:
        window.config_changed_externally()


def _set_active_config(config: AddonConfig) -> None:
    global _active_config
    _active_config = config
    if _speaker is not None:
        _speaker.volume = config.voice_volume


def _on_config_button() -> bool:
    """Add-ons → Config. Returning ``False`` makes Anki open its JSON editor instead."""
    from aqt.qt import QApplication, Qt

    if QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier:
        return False
    open_settings()
    return True


def _make_previews(parent: Any) -> PreviewService:
    assert _context is not None

    def show_notice(text: str) -> None:
        show_tooltip(parent, text, NOTICE_DURATION_MS)

    return PreviewService(
        speaker=_speaker,
        notifier=_tray,
        show_notice=show_notice,
        audio_playing=_card_audio_playing,
        logger=_context.logger,
    )


def _on_settings_closed() -> None:
    """The window closed: hide a tray icon shown only for a preview."""
    global _settings_window
    _settings_window = None
    config = _active_config
    live_tray = (
        config is not None
        and config.enabled
        and config.interventions_enabled
        and config.system_notifications
        and _controller is not None
        and _controller.tracker.is_active
    )
    if _tray is not None and not live_tray:
        _tray.hide()


def _close_settings_window() -> None:
    global _settings_window
    window, _settings_window = _settings_window, None
    if window is not None and window.is_open:
        window.close()


def _register_hooks(controller: ReviewSessionController) -> None:
    from aqt import gui_hooks

    gui_hooks.state_did_change.append(controller.on_state_did_change)
    gui_hooks.reviewer_did_show_question.append(controller.on_question_shown)
    gui_hooks.reviewer_did_show_answer.append(controller.on_answer_shown)
    gui_hooks.reviewer_did_answer_card.append(controller.on_answer_card)
    gui_hooks.reviewer_will_end.append(controller.on_reviewer_will_end)
    gui_hooks.profile_will_close.append(controller.on_profile_will_close)


def _unregister_hooks(controller: ReviewSessionController) -> None:
    from aqt import gui_hooks

    gui_hooks.state_did_change.remove(controller.on_state_did_change)
    gui_hooks.reviewer_did_show_question.remove(controller.on_question_shown)
    gui_hooks.reviewer_did_show_answer.remove(controller.on_answer_shown)
    gui_hooks.reviewer_did_answer_card.remove(controller.on_answer_card)
    gui_hooks.reviewer_will_end.remove(controller.on_reviewer_will_end)
    gui_hooks.profile_will_close.remove(controller.on_profile_will_close)
