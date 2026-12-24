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
when the add-on is disabled. The break timer is never written to disk; the
timing history only if the user turns on ``persist_adaptive_history``.

**Local data (Phase 5).** :class:`~.analytics.ProfileData` belongs to the
open profile: it records focus analytics (if ``analytics_enabled``) and
saves/restores learned timings (if ``persist_adaptive_history``). The
controller reports session events to :data:`_router`, which forwards them
to the current profile's data; the dispatcher reports deliveries the same
way. A profile switch closes the old profile's data (saving what's pending)
before the next profile's is opened, so nothing can be written to the wrong
profile.
"""

from __future__ import annotations

import contextlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from ..core.adaptive import AdaptiveSettings, AdaptiveThresholds, TimingHistory
from ..core.analytics import DeliveryReport, Observation, RecapShown, ReviewActivity
from ..core.breaks import BreakTimer
from ..core.config import AddonConfig, parse_config, requires_tracking_restart
from ..core.distraction import DistractionEvent
from ..core.interventions import InterventionEngine, InterventionMemory
from ..core.messages import MessagePicker, Personality
from ..core.report import LearningSummary, Period, learning_summary
from ..core.session import Clock, EndReason, ReviewSessionTracker
from ..core.storage import StorageError, profile_dir
from ..core.voice import NATURAL_VOICE_FOLDER
from .analytics import (
    DataStatus,
    ProfileData,
    ReportResult,
    ThreadWorker,
    WallClock,
    WorkerFactory,
    local_now,
)
from .companion import CompanionError, CompanionService, CompanionStatus
from .delivery import NOTICE_DURATION_MS, QtSpeaker, TrayNotifier, show_tooltip
from .interventions import InterventionDispatcher
from .menu import AddonMenu, MenuActions
from .previews import PreviewService
from .session_controller import ReviewSessionController, TimerHandle
from .voice import ClipPlayer, QtClipPlayer, VoiceChannel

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
class DataHooks:
    """The settings window's Data tab and the Focus Report: local data actions (Phase 5)."""

    status: Callable[[], DataStatus | None]
    """``None`` when no profile is open."""
    learning: Callable[[], LearningSummary]
    open_report: Callable[[], None]
    export_csv: Callable[[Path], int | None]
    """Sessions written, or ``None`` while it continues in the background. Raises on failure."""
    delete_analytics: Callable[[], bool]
    """``False`` while it continues in the background. Raises on failure."""
    reset_timings: Callable[[], bool]


@dataclass(frozen=True)
class CompanionHooks:
    """The settings window's phone companion section (Phase 6C)."""

    status: Callable[[], CompanionStatus | None]
    """``None`` while the companion is off (or no profile is open)."""
    begin_pairing: Callable[[], None]
    """Raises :class:`~.companion.CompanionError` with a reason to show."""
    cancel_pairing: Callable[[], None]
    answer_confirmation: Callable[[bool], None]
    unpair: Callable[[], None]


@dataclass(frozen=True)
class SettingsHooks:
    """What the settings window gets from this module."""

    load_config: Callable[[], dict[str, Any] | None]
    save_config: Callable[[dict[str, Any]], None]
    make_previews: Callable[[Any], PreviewService]
    """Builds the preview service; the argument is the widget notices appear over."""
    on_closed: Callable[[], None]
    logger: logging.Logger
    data: DataHooks | None = None
    companion: CompanionHooks | None = None


@dataclass(frozen=True)
class ReportHooks:
    """What the Focus Report window gets from this module."""

    load_report: Callable[[Period], ReportResult]
    data: DataHooks
    open_settings: Callable[[], None]
    on_closed: Callable[[], None]
    logger: logging.Logger


class ReportWindowLike(Protocol):
    @property
    def is_open(self) -> bool: ...

    def show(self) -> None: ...

    def bring_to_front(self) -> None: ...

    def close(self) -> None: ...


WindowFactory = Callable[[Any, SettingsHooks], SettingsWindowLike]
ReportFactory = Callable[[Any, ReportHooks], ReportWindowLike]


def _default_window_factory(parent: Any, hooks: SettingsHooks) -> SettingsWindowLike:
    from .settings_dialog import SettingsWindow  # needs real Qt; imported only in Anki

    window: SettingsWindowLike = SettingsWindow(parent, hooks)
    return window


def _default_report_factory(parent: Any, hooks: ReportHooks) -> ReportWindowLike:
    from .report_window import ReportWindow  # needs real Qt; imported only in Anki

    window: ReportWindowLike = ReportWindow(parent, hooks)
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
_voice: VoiceChannel | None = None
"""The one voice channel (system speech and natural-voice recordings)."""
_tray: TrayNotifier | None = None
_settings_window: SettingsWindowLike | None = None
_window_factory: WindowFactory = _default_window_factory
_report_window: ReportWindowLike | None = None
_report_factory: ReportFactory = _default_report_factory
_profile_data: ProfileData | None = None
"""The open profile's local data (analytics, saved timings), if a profile is open."""
_worker_factory: WorkerFactory = ThreadWorker
"""Tests swap in an inline worker."""
_wall_clock: WallClock = local_now
_disconnect_app_signal: Callable[[], None] | None = None
_companion: CompanionService | None = None
"""The phone companion, only while it's on, Anki Bully is enabled and a profile is open."""
_companion_profile: str | None = None
_companion_factory: Callable[..., CompanionService] = CompanionService
"""Tests swap in a service with a fake link."""
_next_session_id = 1
"""Keeps session numbers unique in the log across reconfiguration."""
_history = TimingHistory()
"""Adaptive timing history for the current profile (saved only if the user opts in)."""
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
    global _context, _voice, _tray, _menu
    teardown()
    logger = mw.addonManager.get_logger(module)
    _context = _Context(mw, module, logger, clock)
    config = _load_config(mw.addonManager.getConfig(module), logger)
    _voice = _make_voice(mw, module, config, logger, clock)
    _tray = TrayNotifier(mw, logger)
    _install(config)
    mw.addonManager.setConfigUpdatedAction(module, _on_config_updated)
    # Add-ons → Config opens the settings window; Shift-click keeps Anki's JSON editor.
    mw.addonManager.setConfigAction(module, _on_config_button)
    _register_lifecycle_hooks()
    menu = AddonMenu(
        mw,
        MenuActions(
            open_settings=open_settings,
            open_report=open_report,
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
    global _menu, _voice, _tray, _active_config, _context
    _unregister_lifecycle_hooks()
    _close_settings_window()
    _close_report_window()
    _teardown_tracking(reason)
    _stop_companion()
    _close_profile_data()
    menu, _menu = _menu, None
    if menu is not None:
        menu.remove()
    voice, _voice = _voice, None
    if voice is not None:
        voice.shutdown()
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
        data=_data_hooks(),
        companion=_companion_hooks(),
    )
    _settings_window = _window_factory(_context.mw, hooks)
    _settings_window.show()


def settings_window() -> SettingsWindowLike | None:
    return _settings_window


def open_report() -> None:
    """Show the Focus Report, or bring the one already open to the front."""
    global _report_window
    if _context is None:
        return
    window = _report_window
    if window is not None and window.is_open:
        window.bring_to_front()
        return
    hooks = ReportHooks(
        load_report=_load_report,
        data=_data_hooks(),
        open_settings=open_settings,
        on_closed=_on_report_closed,
        logger=_context.logger,
    )
    _report_window = _report_factory(_context.mw, hooks)
    _report_window.show()


def report_window() -> ReportWindowLike | None:
    return _report_window


def profile_data() -> ProfileData | None:
    """The open profile's local data, if any (created on demand)."""
    return _current_profile_data()


def data_status() -> DataStatus | None:
    data = _current_profile_data()
    return data.status() if data is not None else None


def learning_status() -> LearningSummary:
    config = _active_config or AddonConfig()
    return learning_summary(
        _history,
        adaptive_on=config.enabled and config.adaptive_inactivity,
        fixed_threshold=config.inactivity_threshold_seconds,
        saved=config.enabled and config.persist_adaptive_history,
    )


def export_analytics(target: Path) -> int | None:
    data = _current_profile_data()
    if data is None:
        raise StorageError("no profile is open")
    return data.export_csv(target)


def delete_analytics() -> bool:
    data = _current_profile_data()
    if data is None:
        raise StorageError("no profile is open")
    return data.delete_analytics()


def reset_learned_timings() -> bool:
    data = _current_profile_data()
    if data is not None:
        return data.reset_timings()
    _history.clear()
    return True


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
    _configure_voice(config)
    _apply_companion(config)
    if not config.enabled:
        data = _profile_data
        if data is not None:
            # Opt-outs saved together with switching off apply first, so closing makes
            # no final save the user just declined (a new record, or timings).
            data.configure(
                collect=data.collecting and config.analytics_enabled,
                persist=data.persisting and config.persist_adaptive_history,
            )
        _close_profile_data()  # ends a record left by the restart; stops all saving
        _history.clear()  # nothing tracks profile changes while disabled
        _breaks.end()
        _intervention_memory.reset()
        logger.info("Review session tracking disabled by configuration.")
        return
    _apply_data_settings(config)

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
        observer=_router,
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
    if _profile_data is not None:
        _profile_data.finish_pending_restart()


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
        speaker=_voice if settings.voice else None,
        is_app_active=_app_is_active,
        audio_playing=_card_audio_playing,
        on_delivery=_router.delivery,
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
        _apply_data_settings(config)
        _apply_companion(config)
        logger.info("Configuration updated; applied without restarting the review session.")
    else:
        logger.info("Configuration updated (enabled=%s).", config.enabled)
        companion = _companion
        if companion is not None:
            companion.begin_reconfigure()  # a restart mustn't end the phone's session
        try:
            _install(config)
        finally:
            if companion is not None:
                companion.end_reconfigure()
    window = _settings_window
    if not from_settings_window and window is not None and window.is_open:
        window.config_changed_externally()


def _set_active_config(config: AddonConfig) -> None:
    global _active_config
    _active_config = config
    _configure_voice(config)


def _make_voice(
    mw: AnkiQt, module: str, config: AddonConfig, logger: logging.Logger, clock: Clock
) -> VoiceChannel:
    def start_timer(interval_ms: int, callback: Callable[[], None]) -> TimerHandle:
        # Single shot, parented to the main window; the channel stops and deletes it.
        timer: TimerHandle = mw.progress.timer(interval_ms, callback, False, False, parent=mw)
        return timer

    def make_player(on_finished: Callable[[], None], on_error: Callable[[str], None]) -> ClipPlayer:
        return QtClipPlayer(mw, on_finished, on_error)

    folder = Path(mw.addonManager.addonsFolder(module)) / "voices" / NATURAL_VOICE_FOLDER
    return VoiceChannel(
        system=QtSpeaker(mw, config.voice_volume, logger, clock),
        folder=folder,
        logger=logger,
        start_timer=start_timer,
        player_factory=make_player,
        voice_type=config.voice_type,
        clock=clock,
    )


def _configure_voice(config: AddonConfig) -> None:
    if _voice is not None:
        _voice.volume = config.voice_volume
        _voice.voice_type = config.voice_type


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
        speaker=_voice,
        notifier=_tray,
        show_notice=show_notice,
        audio_playing=_card_audio_playing,
        logger=_context.logger,
    )


# -- Local data (Phase 5) ---------------------------------------------------------------------


class _Router:
    """The controller's :class:`~.session_controller.SessionObserver` and the dispatcher's
    delivery listener: forwards to the open profile's data (if any)."""

    def session_started(self, observation: Observation) -> None:
        if (data := _current_profile_data()) is not None:
            data.session_started(observation)
        if _companion is not None:
            _companion.session_started(on_break=observation.on_break)

    def observe(self, observation: Observation) -> None:
        if _profile_data is not None:  # every tick: no profile lookup
            _profile_data.observe(observation)
        if _companion is not None:
            _companion.observe(on_break=observation.on_break)

    def distraction(self, event: DistractionEvent) -> None:
        if _profile_data is not None:
            _profile_data.distraction(event)

    def review_activity(self, activity: ReviewActivity) -> None:
        if _profile_data is not None:
            _profile_data.review_activity(activity)

    def app_activated(self) -> None:
        if _profile_data is not None:
            _profile_data.app_activated()

    def break_started(self) -> None:
        if _profile_data is not None:
            _profile_data.break_started()

    def session_ended(self, reason: EndReason) -> None:
        if _profile_data is not None:
            _profile_data.session_ended(reason)
        if _companion is not None:
            _companion.session_ended(reason)

    def phone_usage(self, used_seconds: int) -> None:
        if _profile_data is not None:
            _profile_data.phone_usage(used_seconds)

    def profile_opened(self) -> None:
        _current_profile_data()  # opens the new profile's data and restores its timings
        if _active_config is not None:
            _apply_companion(_active_config)  # this profile's phone, if it has one

    def profile_closing(self) -> None:
        _close_report_window()  # it shows this profile's data
        _stop_companion()  # the listener closes with the profile
        _close_profile_data()

    def delivery(self, report: DeliveryReport | RecapShown) -> None:
        data = _profile_data
        if data is None:
            return
        if isinstance(report, DeliveryReport):
            data.delivery(report)
        else:
            data.recap_shown(report)


_router = _Router()


def _profile_name() -> str | None:
    assert _context is not None
    pm = getattr(_context.mw, "pm", None)
    name = getattr(pm, "name", None)
    return name if isinstance(name, str) and name else None


def _current_profile_data() -> ProfileData | None:
    """The open profile's data, (re)opened if the profile changed since last time."""
    global _profile_data
    if _context is None:
        return None
    name = _profile_name()
    data = _profile_data
    if data is not None and data.profile_name == name:
        return data
    _close_profile_data()
    if name is None:
        return None
    try:
        user_files = Path(_context.mw.addonManager.addonsFolder(_context.module)) / "user_files"
    except Exception as exc:
        _context.logger.warning("No folder for local data (%s).", type(exc).__name__)
        return None
    data = ProfileData(
        user_files=user_files,
        profile_name=name,
        history=_history,
        clock=_context.clock,
        logger=_context.logger,
        wall_clock=_wall_clock,
        worker_factory=_worker_factory,
    )
    _profile_data = data
    _configure_data(data, _active_config)
    return data


def _configure_data(data: ProfileData, config: AddonConfig | None) -> None:
    enabled = config is not None and config.enabled
    data.configure(
        collect=enabled and config is not None and config.analytics_enabled,
        persist=enabled and config is not None and config.persist_adaptive_history,
    )


def _apply_data_settings(config: AddonConfig) -> None:
    data = _current_profile_data()
    if data is not None:
        _configure_data(data, config)


def _close_profile_data() -> None:
    global _profile_data
    data, _profile_data = _profile_data, None
    if data is not None:
        data.close()


def _load_report(period: Period) -> ReportResult:
    data = _current_profile_data()
    if data is None:
        return ReportResult(None, "Open a profile to see its Focus Report.")
    return data.load_report(period)


def _data_hooks() -> DataHooks:
    return DataHooks(
        status=data_status,
        learning=learning_status,
        open_report=open_report,
        export_csv=export_analytics,
        delete_analytics=delete_analytics,
        reset_timings=reset_learned_timings,
    )


def _on_report_closed() -> None:
    global _report_window
    _report_window = None


def _close_report_window() -> None:
    global _report_window
    window, _report_window = _report_window, None
    if window is not None and window.is_open:
        window.close()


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


# -- Phone companion (Phase 6C) ----------------------------------------------------------------


def _apply_companion(config: AddonConfig) -> None:
    """Run the companion exactly when it's on, Anki Bully is enabled and a profile is open."""
    global _companion, _companion_profile
    if _context is None:
        return
    name = _profile_name()
    wanted = config.enabled and config.mobile_companion and name is not None
    current = _companion
    if (
        current is not None
        and wanted
        and current.port == config.mobile_companion_port
        and _companion_profile == name
    ):
        return
    _stop_companion()
    if not wanted:
        return
    context = _context
    profile = name

    def folder(create: bool) -> Path | None:
        user_files = Path(context.mw.addonManager.addonsFolder(context.module)) / "user_files"
        assert profile is not None
        return profile_dir(user_files, profile, create=create)

    def post_to_main(call: Callable[[], None]) -> None:
        context.mw.taskman.run_on_main(call)

    service = _companion_factory(
        folder=folder,
        port=config.mobile_companion_port,
        clock=context.clock,
        logger=context.logger,
        post_to_main=post_to_main,
        events=active_controller,
    )
    try:
        service.start()
    except Exception as exc:  # never let the companion stop Anki Bully from loading
        context.logger.warning("Phone companion couldn't start (%s).", type(exc).__name__)
        service.stop()
        return
    _companion, _companion_profile = service, name
    context.logger.info("Phone companion on.")
    controller = _controller
    if controller is not None and controller.tracker.is_active:
        service.session_started(on_break=controller.tracker.detection_suspended)


def _stop_companion() -> None:
    global _companion, _companion_profile
    service, _companion = _companion, None
    _companion_profile = None
    if service is None:
        return
    try:
        service.stop()
    except Exception as exc:
        if _context is not None:
            _context.logger.warning("Phone companion stop failed (%s).", type(exc).__name__)
    controller = _controller
    if controller is not None:
        controller.phone_episode_ended()
        controller.set_phone_monitored(False)


def companion() -> CompanionService | None:
    return _companion


def companion_status() -> CompanionStatus | None:
    return _companion.status() if _companion is not None else None


def begin_companion_pairing() -> None:
    if _companion is None:
        raise CompanionError("Turn on the phone companion and save first.")
    _companion.begin_pairing()


def cancel_companion_pairing() -> None:
    if _companion is not None:
        _companion.cancel_pairing()


def answer_companion_confirmation(codes_match: bool) -> None:
    if _companion is not None:
        _companion.answer_confirmation(codes_match)


def unpair_companion() -> None:
    if _companion is not None:
        _companion.unpair()


def _companion_hooks() -> CompanionHooks:
    return CompanionHooks(
        status=companion_status,
        begin_pairing=begin_companion_pairing,
        cancel_pairing=cancel_companion_pairing,
        answer_confirmation=answer_companion_confirmation,
        unpair=unpair_companion,
    )


# -- Add-on updates and removal ----------------------------------------------------------------
# These belong to the add-on as a whole, not to a review session, so they live here
# (registered by setup(), removed by teardown()) rather than on the controller, and
# stay registered while the add-on is switched off.


def _on_addon_will_install(manager: Any, module: str) -> None:
    """Anki is about to update this add-on: let go of open files (see ProfileData)."""
    if _context is None or module != _context.module:
        return
    if _voice is not None:
        _voice.release_files()  # Windows can't replace a recording that's open
    _stop_companion()  # closes the port; the new version starts it again
    data = _profile_data
    if data is not None:
        released = data.pause_for_update()
        _context.logger.info(
            "Add-on update: focus data files %s.", "released" if released else "still busy"
        )


def _on_addon_did_install(manager: Any, module: str) -> None:
    if _context is None or module != _context.module:
        return
    if _profile_data is not None:
        _profile_data.resume_after_update()
    if _active_config is not None:
        _apply_companion(_active_config)


def _on_addons_will_delete(dialog: Any, ids: list[str]) -> None:
    """The user is removing this add-on: stop completely, so nothing writes afterwards."""
    if _context is None or _context.module not in ids:
        return
    _context.logger.info("Anki Bully is being removed; stopping now.")
    teardown()


def _on_card_audio_started(player: Any, tag: Any) -> None:
    """Anki began playing card audio: our voice gives way (Anki's audio is untouched)."""
    if _voice is not None:
        _voice.on_card_audio_started()


_lifecycle_hooks_registered = False


def _register_lifecycle_hooks() -> None:
    global _lifecycle_hooks_registered
    from aqt import gui_hooks

    _lifecycle_hooks_registered = True
    gui_hooks.addon_manager_will_install_addon.append(_on_addon_will_install)
    gui_hooks.addon_manager_did_install_addon.append(_on_addon_did_install)
    gui_hooks.addons_dialog_will_delete_addons.append(_on_addons_will_delete)
    gui_hooks.av_player_did_begin_playing.append(_on_card_audio_started)


def _unregister_lifecycle_hooks() -> None:
    global _lifecycle_hooks_registered
    if not _lifecycle_hooks_registered:
        return  # teardown() without setup(): nothing to remove (and maybe no aqt)
    _lifecycle_hooks_registered = False
    from aqt import gui_hooks

    with contextlib.suppress(ValueError):
        gui_hooks.addon_manager_will_install_addon.remove(_on_addon_will_install)
    with contextlib.suppress(ValueError):
        gui_hooks.addon_manager_did_install_addon.remove(_on_addon_did_install)
    with contextlib.suppress(ValueError):
        gui_hooks.addons_dialog_will_delete_addons.remove(_on_addons_will_delete)
    with contextlib.suppress(ValueError):
        gui_hooks.av_player_did_begin_playing.remove(_on_card_audio_started)


def _register_hooks(controller: ReviewSessionController) -> None:
    from aqt import gui_hooks

    gui_hooks.state_did_change.append(controller.on_state_did_change)
    gui_hooks.reviewer_did_show_question.append(controller.on_question_shown)
    gui_hooks.reviewer_did_show_answer.append(controller.on_answer_shown)
    gui_hooks.reviewer_did_answer_card.append(controller.on_answer_card)
    gui_hooks.reviewer_will_end.append(controller.on_reviewer_will_end)
    gui_hooks.profile_will_close.append(controller.on_profile_will_close)
    gui_hooks.profile_did_open.append(controller.on_profile_did_open)


def _unregister_hooks(controller: ReviewSessionController) -> None:
    from aqt import gui_hooks

    gui_hooks.state_did_change.remove(controller.on_state_did_change)
    gui_hooks.reviewer_did_show_question.remove(controller.on_question_shown)
    gui_hooks.reviewer_did_show_answer.remove(controller.on_answer_shown)
    gui_hooks.reviewer_did_answer_card.remove(controller.on_answer_card)
    gui_hooks.reviewer_will_end.remove(controller.on_reviewer_will_end)
    gui_hooks.profile_will_close.remove(controller.on_profile_will_close)
    gui_hooks.profile_did_open.remove(controller.on_profile_did_open)
