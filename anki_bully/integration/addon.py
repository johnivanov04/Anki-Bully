"""Wires the add-on into a running Anki instance.

``aqt`` is imported for type checking at module level and at runtime only
inside functions that run in Anki. The main window is passed in by the entry
point, which keeps this module importable (and testable with fakes) outside
Anki.

Repeated initialization is safe: :func:`setup` first tears down anything a
previous call installed, so hooks, signal connections and timers are never
registered twice.

The adaptive timing history lives here, at module level, so it survives
review sessions and config changes within a profile. It is cleared when the
profile closes (switching profiles or quitting) and when tracking is
disabled. It is never written to disk.
"""

from __future__ import annotations

import contextlib
import logging
import time
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..core.adaptive import AdaptiveSettings, AdaptiveThresholds, TimingHistory
from ..core.config import AddonConfig, parse_config
from ..core.session import Clock, EndReason, ReviewSessionTracker
from .session_controller import ReviewSessionController, TimerHandle

if TYPE_CHECKING:
    from aqt.main import AnkiQt

_controller: ReviewSessionController | None = None
_disconnect_app_signal: Callable[[], None] | None = None
_next_session_id = 1
"""Keeps session numbers unique in the log across reconfiguration."""
_history = TimingHistory()
"""Adaptive timing history for the current profile (in memory only)."""


def setup(mw: AnkiQt, module: str, *, clock: Clock = time.monotonic) -> AddonConfig:
    """Load configuration and (re)install review session tracking.

    ``clock`` exists for tests; Anki always uses the monotonic default.
    """
    logger = mw.addonManager.get_logger(module)
    config = _load_config(mw.addonManager.getConfig(module), logger)
    _install(mw, config, logger, clock)
    mw.addonManager.setConfigUpdatedAction(
        module, lambda raw: _on_config_updated(mw, raw, logger, clock)
    )
    logger.info("Anki Bully loaded (enabled=%s).", config.enabled)
    return config


def teardown(reason: EndReason = EndReason.RECONFIGURED) -> None:
    """Remove hooks and signal connections, end any session and stop the timer.

    Safe to call repeatedly. Keeps the adaptive history.
    """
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


def active_controller() -> ReviewSessionController | None:
    """The currently installed controller, if tracking is enabled."""
    return _controller


def timing_history() -> TimingHistory:
    """The current profile's in-memory adaptive timing history."""
    return _history


def _load_config(raw: dict[str, Any] | None, logger: logging.Logger) -> AddonConfig:
    result = parse_config(raw)
    for warning in result.warnings:
        logger.warning(warning)
    return result.config


def _install(mw: AnkiQt, config: AddonConfig, logger: logging.Logger, clock: Clock) -> None:
    global _controller, _disconnect_app_signal
    teardown(EndReason.RECONFIGURED)
    if not config.enabled:
        _history.clear()  # nothing tracks profile changes while disabled
        logger.info("Review session tracking disabled by configuration.")
        return

    from aqt.qt import Qt
    from aqt.sound import av_player

    app = mw.app

    def start_timer(interval_ms: int, callback: Callable[[], None]) -> TimerHandle:
        # Anki's own timer helper: runs on the Qt event loop (never blocks the UI),
        # skips ticks while a progress dialog is open or no collection is loaded,
        # and is parented to the main window so it can't outlive it.
        timer: TimerHandle = mw.progress.timer(interval_ms, callback, True, True, parent=mw)
        return timer

    def is_app_active() -> bool:
        return bool(app.applicationState() == Qt.ApplicationState.ApplicationActive)

    def in_anki_dialog() -> bool:
        # Another of Anki's own windows (browser, editor, deck options, ...) is
        # active. activeWindow() is None when Anki isn't the active application.
        window = app.activeWindow()
        return window is not None and window is not mw

    def audio_playing() -> bool:
        return av_player.current_player is not None

    tracker = ReviewSessionTracker(
        config.inactivity_threshold_seconds,
        clock,
        first_session_id=_next_session_id,
        adaptive=AdaptiveThresholds(_history, AdaptiveSettings(enabled=config.adaptive_inactivity)),
        focus_grace_seconds=config.focus_loss_grace_seconds,
        report_focus_loss=config.focus_loss_detection,
    )
    controller = ReviewSessionController(
        tracker,
        current_state=lambda: str(mw.state),
        start_timer=start_timer,
        logger=logger,
        is_app_active=is_app_active,
        in_anki_dialog=in_anki_dialog,
        audio_playing=audio_playing,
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


def _on_config_updated(
    mw: AnkiQt, raw: dict[str, Any] | None, logger: logging.Logger, clock: Clock
) -> None:
    config = _load_config(raw, logger)
    logger.info("Configuration updated (enabled=%s).", config.enabled)
    _install(mw, config, logger, clock)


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
