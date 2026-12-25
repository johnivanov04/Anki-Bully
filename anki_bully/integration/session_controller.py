"""Connects Anki's hooks and Qt application state to the core session tracker.

The controller's ``on_*`` methods are registered as ``aqt.gui_hooks``
callbacks (and one Qt signal slot) by :mod:`anki_bully.integration.addon`.
The controller itself imports nothing from Anki or Qt. It receives the
main-window state, application/dialog/audio state and a timer factory as
callables, so tests can drive it with fakes.

It also owns intentional breaks (started from the Tools menu) and forwards
distraction events and lifecycle changes to the optional
:class:`~.interventions.InterventionDispatcher`, and session events to an
optional :class:`SessionObserver` (local analytics, saved learned timings).
Observers can't affect detection or interventions: they only receive
copies of what happened, and their failures are logged and ignored.

Logging is content-free: session/incident numbers, durations, counts,
thresholds and phases only.
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Callable, Sequence
from typing import Protocol

from ..core.adaptive import ObservationResult, ThresholdSource
from ..core.analytics import Observation, ReviewActivity
from ..core.breaks import BreakTimer
from ..core.common import TIMED_PHASES, ReviewPhase
from ..core.distraction import DistractionEvent, DistractionKind
from ..core.session import EndReason, ReviewSessionTracker, describe_summary
from .interventions import InterventionDispatcher

INACTIVITY_CHECK_INTERVAL_MS = 1000
"""How often to poll the tracker. Each poll is a few comparisons."""

REVIEW_STATE = "review"
TRANSIENT_STATES = frozenset({"resetRequired"})
"""States Anki passes through without tearing down the reviewer."""


class CardLike(Protocol):
    """The only part of ``anki.cards.Card`` we touch: its opaque numeric ID."""

    @property
    def id(self) -> int: ...


class TimerHandle(Protocol):
    """The subset of ``QTimer`` the controller uses."""

    def stop(self) -> None: ...
    def deleteLater(self) -> None: ...  # noqa: N802 (Qt API name)


TimerFactory = Callable[[int, Callable[[], None]], TimerHandle]
"""Starts a repeating timer: ``(interval_ms, callback) -> handle``."""

DistractionListener = Callable[[DistractionEvent], None]
"""Receives every distraction signal. Act only on ``event.new_incident`` to avoid double-acting."""


class SessionObserver(Protocol):
    """Receives review-session events after detection has handled them (Phase 5)."""

    def session_started(self, observation: Observation) -> None: ...
    def observe(self, observation: Observation) -> None: ...
    def distraction(self, event: DistractionEvent) -> None: ...
    def review_activity(self, activity: ReviewActivity) -> None: ...
    def app_activated(self) -> None: ...
    def break_started(self) -> None: ...
    def session_ended(self, reason: EndReason) -> None: ...
    def profile_opened(self) -> None: ...
    def phone_usage(self, used_seconds: int) -> None: ...
    def profile_closing(self) -> None:
        """The profile is closing: save what's pending. Called before the history is cleared."""


def _yes() -> bool:
    return True


def _no() -> bool:
    return False


class ReviewSessionController:
    def __init__(
        self,
        tracker: ReviewSessionTracker,
        *,
        current_state: Callable[[], str],
        start_timer: TimerFactory,
        logger: logging.Logger,
        is_app_active: Callable[[], bool] = _yes,
        in_anki_dialog: Callable[[], bool] = _no,
        audio_playing: Callable[[], bool] = _no,
        distraction_listeners: Sequence[DistractionListener] = (),
        breaks: BreakTimer | None = None,
        interventions: InterventionDispatcher | None = None,
        show_notice: Callable[[str], None] | None = None,
        observer: SessionObserver | None = None,
    ) -> None:
        self._tracker = tracker
        self._current_state = current_state
        self._start_timer = start_timer
        self._logger = logger
        self._is_app_active = is_app_active
        self._in_anki_dialog = in_anki_dialog
        self._audio_playing = audio_playing
        self._listeners = tuple(distraction_listeners)
        self._timer: TimerHandle | None = None
        self._threshold_sources = dict.fromkeys(TIMED_PHASES, ThresholdSource.FIXED)
        self._breaks = breaks
        self._interventions = interventions
        self._show_notice = show_notice
        self._observer = observer
        self._phone_monitored = False
        if breaks is not None and breaks.active(tracker.clock()):
            tracker.suspend_detection()  # a break survives reconfiguration

    @property
    def tracker(self) -> ReviewSessionTracker:
        return self._tracker

    @property
    def timer_running(self) -> bool:
        return self._timer is not None

    # -- Lifecycle ----------------------------------------------------------

    def resume_if_reviewing(self) -> None:
        """Start a session right away if Anki is already in review mode.

        Used after (re)installation, e.g. when the config changes mid-review.
        """
        if self._current_state() == REVIEW_STATE:
            self._ensure_session()

    def shutdown(self, reason: EndReason) -> None:
        """End any active session, release the timer and stop speech.

        Safe to call repeatedly. The controller stays usable afterwards (a
        profile switch reuses it).
        """
        self._end_session(reason)
        self._stop_timer()
        if self._interventions is not None:
            self._interventions.shutdown()

    @property
    def interventions(self) -> InterventionDispatcher | None:
        return self._interventions

    def replace_interventions(self, interventions: InterventionDispatcher | None) -> None:
        """Apply new intervention settings without restarting the session.

        Used when only intervention/alert settings changed: detection timers,
        the open incident and the session keep running. Shared state
        (cooldown, escalation) lives in the engines' common memory.
        """
        old, self._interventions = self._interventions, interventions
        if old is not None and old is not interventions:
            old.shutdown()

    # -- Intentional breaks ---------------------------------------------------

    def start_break(self, seconds: float) -> None:
        """Start (or restart) a break: suspend detection and interventions."""
        if self._breaks is None:
            return
        self._breaks.start(self._tracker.clock(), seconds)
        self._tracker.suspend_detection()
        if self._interventions is not None:
            self._interventions.on_break_started()
        if self._tracker.is_active:
            self._notify(lambda o: o.break_started())
            self._observe()
        length = _describe_minutes(seconds)
        self._logger.info("Break started (%s). Distraction detection paused.", length)
        self._notice(f"Break started: {length}. Distraction detection is paused.")

    def end_break(self) -> None:
        """End a break early (manual resumption)."""
        if self._breaks is None:
            return
        elapsed = self._breaks.elapsed(self._tracker.clock())
        if not self._breaks.end():
            return
        self._resume_detection()
        self._observe()
        self._logger.info("Break ended early after %.0f s.", elapsed or 0.0)
        self._notice("Break over. Distraction detection is back on.")

    def break_remaining(self) -> float | None:
        if self._breaks is None:
            return None
        return self._breaks.remaining(self._tracker.clock())

    def check_break_expiry(self) -> None:
        """End a break whose time is up. Called every tick and before a session starts."""
        if self._breaks is None or not self._breaks.collect_expired(self._tracker.clock()):
            return
        self._resume_detection()
        self._observe()
        self._logger.info("Break over (time is up). Distraction detection resumed.")
        if self._tracker.is_active and self._is_app_active():
            self._notice("Break over. Distraction detection is back on.")

    # -- gui_hooks callbacks ------------------------------------------------

    def on_state_did_change(self, new_state: str, old_state: str) -> None:
        if new_state == REVIEW_STATE:
            self._ensure_session()
        elif new_state not in TRANSIENT_STATES:
            self._end_session(EndReason.LEFT_REVIEW)

    def on_question_shown(self, card: CardLike) -> None:
        # Anki shows the first question while entering review, before
        # state_did_change fires, so a question may be what starts a session.
        if self._current_state() != REVIEW_STATE:
            self._logger.debug("Ignored question shown outside review mode.")
            return
        self._ensure_session()
        if self._tracker.question_shown(card.id):
            self._log_phase_threshold()
            self._review_activity(ReviewActivity.QUESTION)

    def on_answer_shown(self, card: CardLike) -> None:
        if not self._tracker.answer_shown(card.id):
            self._logger.debug("Ignored duplicate or out-of-order answer reveal.")
            return
        self._log_observation(self._tracker.last_observation)
        self._log_phase_threshold()
        self._review_activity(ReviewActivity.ANSWER)

    def on_answer_card(self, reviewer: object, card: CardLike, ease: int) -> None:
        before = self._tracker.last_observation
        review = self._tracker.card_graded(card.id)
        if review is None:
            self._logger.debug("Ignored duplicate or out-of-order grade.")
            return
        if self._tracker.last_observation is not before:
            self._log_observation(self._tracker.last_observation)
        self._review_activity(ReviewActivity.GRADE)
        revealed = (
            f"{review.answer_revealed_after:.1f} s"
            if review.answer_revealed_after is not None
            else "never"
        )
        self._logger.debug(
            "Card graded after %.1f s (answer revealed: %s); %d review(s) this session.",
            review.graded_after,
            revealed,
            self._tracker.reviews_completed,
        )

    def on_reviewer_will_end(self) -> None:
        self._end_session(EndReason.LEFT_REVIEW)

    def on_profile_did_open(self) -> None:
        self._notify(lambda o: o.profile_opened())

    def on_profile_will_close(self) -> None:
        self.shutdown(EndReason.PROFILE_CLOSED)
        if self._interventions is not None:
            self._interventions.on_profile_closed()
        if self._breaks is not None and self._breaks.end():
            self._tracker.resume_detection(app_active=True)
            self._logger.info("Break cancelled (profile closed).")
        self._notify(lambda o: o.profile_closing())  # saves learned timings before they're cleared
        adaptive = self._tracker.adaptive
        if adaptive is not None:
            adaptive.history.clear()
            self._threshold_sources = dict.fromkeys(TIMED_PHASES, ThresholdSource.FIXED)
            self._logger.info("Adaptive timing history cleared (profile closed).")

    # -- Qt signal slot -------------------------------------------------------

    def on_app_state_changed(self, *_args: object) -> None:
        """Slot for ``QGuiApplication.applicationStateChanged``.

        Only whether Anki itself is the active application is used; nothing
        about other applications is observed.
        """
        if not self._tracker.is_active:
            return
        if not self._is_app_active():
            self._tracker.app_deactivated()
            self._logger.debug("Anki is no longer the active application.")
            return
        if self._interventions is not None:
            self._interventions.on_app_activated(self._tracker.session_id)
        away = self._tracker.app_activated()
        self._notify(lambda o: o.app_activated())
        self._observe()
        if away is None:
            return
        if away >= self._tracker.focus_grace_seconds:
            self._logger.info("Returned to Anki after %.1f s away.", away)
        else:
            self._logger.debug("Brief focus change (%.1f s) ignored.", away)

    # -- Phone companion (main thread; see integration/companion.py) ----------

    def phone_distraction(self, started_at: float, *, continued: bool = False) -> None:
        """The paired Android phone reports distracting app use since ``started_at``.

        ``continued``: the episode was open before a settings restart and is handed
        to the new session; it continues its incident rather than starting one.
        """
        tracker = self._tracker
        if not tracker.is_active or tracker.detection_suspended:
            return
        elapsed = max(0.0, tracker.clock() - started_at)
        event = tracker.record_distraction(
            DistractionKind.PHONE, elapsed, 0.0, ThresholdSource.COMPANION
        )
        if event is None:
            return
        self._log_distraction(event)
        for listener in self._listeners:
            try:
                listener(event)
            except Exception:
                self._logger.exception("Distraction listener failed.")
        self._notify(functools.partial(_report_distraction, event=event))
        self._observe()
        if self._interventions is not None:
            try:
                if continued:
                    self._interventions.engine.continue_incident(tracker.distraction_state())
                self._interventions.on_tick(tracker.distraction_state())
            except Exception:
                self._logger.exception("Intervention failed.")

    def phone_episode_ended(self) -> None:
        """The phone episode is over: cleared, or the phone can no longer tell."""
        if self._tracker.end_distraction(DistractionKind.PHONE):
            self._logger.info("Phone distraction episode ended.")
            self._observe()

    def phone_usage(self, used_seconds: int) -> None:
        """An iPhone usage threshold (cumulative use this session): a point event."""
        tracker = self._tracker
        if not tracker.is_active or tracker.detection_suspended:
            return
        self._notify(lambda o: o.phone_usage(used_seconds))
        if self._interventions is not None:
            try:
                self._interventions.nudge(tracker.distraction_state(), used_seconds)
            except Exception:
                self._logger.exception("Intervention failed.")

    def set_phone_monitored(self, monitored: bool) -> None:
        """Whether a paired Android phone confirms it can observe phone use right now."""
        if monitored == self._phone_monitored:
            return
        self._phone_monitored = monitored
        self._observe()  # the time so far is accounted under the previous observation

    # -- Timer --------------------------------------------------------------

    def on_timer_tick(self) -> None:
        if not self._tracker.is_active:
            self._stop_timer()
            return
        self.check_break_expiry()
        in_dialog = self._in_anki_dialog()
        events = self._tracker.poll(in_anki_dialog=in_dialog, audio_playing=self._audio_playing())
        for event in events:
            self._log_distraction(event)
            for listener in self._listeners:
                try:
                    listener(event)
                except Exception:
                    self._logger.exception("Distraction listener failed.")
            self._notify(functools.partial(_report_distraction, event=event))
        self._observe(in_dialog)
        if self._interventions is not None:
            # Level-triggered: re-evaluated every tick, so a distraction that
            # outlasts the cooldown is still caught, and a resolved one never is.
            try:
                self._interventions.on_tick(self._tracker.distraction_state())
            except Exception:
                self._logger.exception("Intervention failed.")

    # -- Internals ----------------------------------------------------------

    def _ensure_session(self) -> None:
        self.check_break_expiry()
        session_id = self._tracker.start_session()
        if session_id is not None:
            self._logger.info(
                "Review session %d started (fixed inactivity threshold %g s, "
                "adaptive=%s, focus-loss grace %g s).",
                session_id,
                self._tracker.inactivity_threshold_seconds,
                self._tracker.adaptive is not None and self._tracker.adaptive.settings.enabled,
                self._tracker.focus_grace_seconds,
            )
            if self._tracker.detection_suspended:
                self._logger.info("On a break: distraction detection paused until it ends.")
            if not self._is_app_active():
                self._tracker.app_deactivated()
            self._notify(lambda o: o.session_started(self._observation()))
        if self._timer is None:
            self._timer = self._start_timer(INACTIVITY_CHECK_INTERVAL_MS, self.on_timer_tick)

    def _end_session(self, reason: EndReason) -> None:
        was_active = self._tracker.is_active
        if was_active:
            self._observe()  # account up to the end with the last state
        summary = self._tracker.end_session(reason)
        if was_active:
            self._notify(lambda o: o.session_ended(reason))
        if self._interventions is not None:
            # Saving the config mid-review restarts the session; keep its counts.
            self._interventions.on_session_ended(
                carry_over=reason is EndReason.RECONFIGURED and summary is not None
            )
        if summary is not None:
            self._logger.info(describe_summary(summary))
            adaptive = self._tracker.adaptive
            if adaptive is not None:
                history = adaptive.history
                self._logger.info(
                    "Adaptive timing history: question %d/%d, answer %d/%d observations.",
                    history.count(ReviewPhase.QUESTION),
                    history.window_size,
                    history.count(ReviewPhase.ANSWER),
                    history.window_size,
                )
        self._stop_timer()

    def _resume_detection(self) -> None:
        self._tracker.resume_detection(app_active=self._is_app_active())

    # -- Observer (analytics) ---------------------------------------------------------

    def _observation(self, in_dialog: bool | None = None) -> Observation:
        tracker = self._tracker
        state = tracker.distraction_state()
        return Observation(
            on_break=tracker.detection_suspended,
            distracted_by=state.active if state is not None and state.distracted else (),
            in_anki_dialog=self._in_anki_dialog() if in_dialog is None else in_dialog,
            phone_monitored=self._phone_monitored,
        )

    def _observe(self, in_dialog: bool | None = None) -> None:
        if self._observer is not None and self._tracker.is_active:
            self._notify(lambda o: o.observe(self._observation(in_dialog)))

    def _review_activity(self, activity: ReviewActivity) -> None:
        self._notify(lambda o: o.review_activity(activity))
        self._observe()

    def _notify(self, call: Callable[[SessionObserver], object]) -> None:
        """Call the observer; failures are logged (by type) and never affect review."""
        observer = self._observer
        if observer is None:
            return
        try:
            call(observer)
        except Exception as exc:
            self._logger.warning("Focus analytics failed (%s).", type(exc).__name__)

    def _notice(self, text: str) -> None:
        if self._show_notice is None:
            return
        try:
            self._show_notice(text)
        except Exception as exc:
            self._logger.warning("In-app notice failed (%s).", type(exc).__name__)

    def _stop_timer(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    def _log_phase_threshold(self) -> None:
        phase = self._tracker.phase
        threshold = self._tracker.current_threshold
        if phase not in TIMED_PHASES or threshold is None:
            return
        self._logger.debug(
            "%s phase threshold %.1f s (%s, %d observations).",
            phase.capitalize(),
            threshold.seconds,
            threshold.source,
            threshold.observations,
        )
        if self._threshold_sources[phase] != threshold.source:
            self._threshold_sources[phase] = threshold.source
            self._logger.info(
                "%s-phase inactivity threshold is now %s: %.1f s (from %d observations).",
                phase.capitalize(),
                threshold.source,
                threshold.seconds,
                threshold.observations,
            )

    def _log_observation(self, result: ObservationResult | None) -> None:
        if result is None:
            return
        self._logger.debug(
            "%s phase took %.1f s: %s.", result.phase.capitalize(), result.seconds, result.outcome
        )

    def _log_distraction(self, event: DistractionEvent) -> None:
        if event.kind is DistractionKind.INACTIVITY:
            detail = (
                f"inactivity: no review activity for {event.elapsed_seconds:.1f} s "
                f"({event.threshold_source} threshold {event.threshold_seconds:.1f} s"
            )
        elif event.kind is DistractionKind.FOCUS_LOSS:
            detail = (
                f"focus loss: Anki not active for {event.elapsed_seconds:.1f} s "
                f"(grace {event.threshold_seconds:g} s"
            )
        elif event.kind is DistractionKind.PHONE:
            detail = f"phone: distracting apps for {event.elapsed_seconds:.1f} s (paired phone"
        else:  # future kinds
            detail = f"{event.kind}: {event.elapsed_seconds:.1f} s ("
        self._logger.info(
            "Distraction incident %d in review session %d%s: %s, phase=%s).",
            event.incident_id,
            event.session_id,
            "" if event.new_incident else " (continued)",
            detail,
            event.phase,
        )


def _report_distraction(observer: SessionObserver, *, event: DistractionEvent) -> None:
    observer.distraction(event)


def _describe_minutes(seconds: float) -> str:
    minutes = seconds / 60
    if minutes == int(minutes):
        return f"{int(minutes)} minute{'s' if minutes != 1 else ''}"
    return f"{seconds:g} s"
