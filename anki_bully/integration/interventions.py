"""Executes intervention decisions: in-app notices, OS notifications and speech.

:class:`InterventionDispatcher` is called by the controller on every poll
tick with the tracker's current distraction state, asks the pure
:class:`~..core.interventions.InterventionEngine` whether to intervene now,
and carries out the :func:`~..core.interventions.plan_delivery` plan. Like the controller, it
imports nothing from Anki or Qt. The delivery mechanisms arrive as callables
and small protocols, which :mod:`.delivery` implements with Qt.

Every delivery is non-fatal: an exception from a channel is logged (by
exception type only, since a message could carry custom text) and the other
channels still run. Message text is never logged.

Each delivery is also reported to an optional ``on_delivery`` callback
(local analytics) as a :class:`~..core.analytics.DeliveryReport`: which
incident it was for and whether a channel confirmed it, never its text.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Protocol

from ..core.analytics import DeliveryReport, RecapShown
from ..core.common import Clock
from ..core.distraction import DistractionState
from ..core.interventions import (
    Intervention,
    InterventionEngine,
    InterventionOutcome,
    plan_delivery,
)
from ..core.messages import SpokenPart

NOTIFICATION_TITLE = "Anki Bully"
IN_APP_DURATION_MS = 7000
DEFERRED_PREFIX = "While you were away: "
DEFERRED_MAX_AGE_SECONDS = 600.0
"""A message held for when Anki is active again is dropped after this long."""


class Speaker(Protocol):
    def prepare(self) -> None:
        """Load the speech engine ahead of the first message (optional)."""

    def is_speaking(self) -> bool: ...

    def speak(self, text: str, *, parts: Sequence[SpokenPart] = ()) -> bool:
        """Start speaking without blocking. ``False`` if speech is unavailable.

        ``parts`` lets the voice channel use recordings of built-in lines."""

    def stop(self) -> None: ...

    def shutdown(self) -> None:
        """Stop and release the engine. It may be recreated by a later ``speak``."""


class SystemNotifier(Protocol):
    def available(self) -> bool: ...

    def notify(self, title: str, text: str) -> bool:
        """Show an OS notification. ``False`` if it couldn't be shown."""

    def hide(self) -> None:
        """Remove anything shown in the system tray or menu bar between sessions."""

    def shutdown(self) -> None: ...


ShowInApp = Callable[[str, int], None]
"""Shows ``text`` inside Anki for ``duration_ms`` without taking focus."""
DeliveryListener = Callable[[DeliveryReport | RecapShown], None]


def _yes() -> bool:
    return True


def _no() -> bool:
    return False


@dataclass(frozen=True)
class _Deferred:
    text: str
    session_id: int
    created_at: float
    confirmed: bool = False
    """Another channel already delivered this intervention."""


class InterventionDispatcher:
    def __init__(
        self,
        engine: InterventionEngine,
        *,
        logger: logging.Logger,
        clock: Clock,
        show_in_app: ShowInApp,
        system_notifier: SystemNotifier | None = None,
        speaker: Speaker | None = None,
        is_app_active: Callable[[], bool] = _yes,
        audio_playing: Callable[[], bool] = _no,
        on_delivery: DeliveryListener | None = None,
    ) -> None:
        self._engine = engine
        self._on_delivery = on_delivery
        self._logger = logger
        self._clock = clock
        self._show_in_app = show_in_app
        self._notifier = system_notifier
        self._speaker = speaker
        self._is_app_active = is_app_active
        self._audio_playing = audio_playing
        self._deferred: _Deferred | None = None
        if speaker is not None and engine.settings.voice:
            self._safely("Speech engine setup", speaker.prepare)

    @property
    def engine(self) -> InterventionEngine:
        return self._engine

    @property
    def has_deferred_message(self) -> bool:
        return self._deferred is not None

    # -- Events from the controller -----------------------------------------

    def on_tick(self, state: DistractionState | None) -> None:
        """Evaluate the current distraction state (called on every poll tick)."""
        decision = self._engine.evaluate(state)
        self._log_resolved(decision.resolved_unaddressed)
        if decision.outcome is InterventionOutcome.COOLDOWN:
            self._logger.info(
                "Intervention for distraction incident %s waits for the cooldown (%.1f s left); "
                "it will be delivered then if the distraction is still going.",
                decision.incident_id,
                decision.cooldown_remaining,
            )
        elif decision.intervention is not None:
            self._deliver(decision.intervention)

    def nudge(self, state: DistractionState | None, used_seconds: int) -> None:
        """An iPhone usage threshold: remind once now, or drop it (never queued)."""
        decision = self._engine.nudge(state, used_seconds)
        self._log_resolved(decision.resolved_unaddressed)
        if decision.intervention is not None:
            self._deliver(decision.intervention)
        elif decision.outcome is InterventionOutcome.DROPPED:
            self._logger.info(
                "Phone usage reached %d s this session; no reminder (%s).",
                used_seconds,
                "an incident is open"
                if decision.incident_id is not None
                else "cooldown"
                if decision.cooldown_remaining > 0
                else "no review session",
            )

    def on_app_activated(self, session_id: int | None) -> None:
        """Anki is the active application again: show a message held for this moment."""
        deferred, self._deferred = self._deferred, None
        if deferred is None or session_id != deferred.session_id:
            return
        age = self._clock() - deferred.created_at
        if age > DEFERRED_MAX_AGE_SECONDS:
            self._logger.debug("Dropped a held intervention message (%.0f s old).", age)
            return
        if self._safely(
            "In-app notification", self._show_in_app, deferred.text, IN_APP_DURATION_MS
        ):
            self._logger.info("Showed the intervention held while Anki was in the background.")
            self._report(RecapShown(deferred.session_id, first_confirmation=not deferred.confirmed))

    def on_session_ended(self, *, carry_over: bool = False) -> None:
        """The review session ended; ``carry_over`` if only because the config was saved."""
        self._log_resolved(self._engine.end_session(carry_over=carry_over))
        self._deferred = None
        if self._speaker is not None:
            self._safely("Speech stop", self._speaker.stop)
        if self._notifier is not None:
            self._safely("System notification cleanup", self._notifier.hide)

    def on_profile_closed(self) -> None:
        """Forget cooldown and session counts: the next profile starts clean."""
        self._engine.memory.reset()

    def on_break_started(self) -> None:
        self._deferred = None
        if self._speaker is not None:
            self._safely("Speech stop", self._speaker.stop)

    def shutdown(self) -> None:
        """Stop speech and hide the tray icon. Safe to call repeatedly.

        The speech engine and tray icon are shared and owned by
        :mod:`.addon`, which releases them when the add-on is torn down.
        """
        self._deferred = None
        if self._speaker is not None:
            self._safely("Speech stop", self._speaker.stop)
        if self._notifier is not None:
            self._safely("System notification cleanup", self._notifier.hide)

    # -- Internals ----------------------------------------------------------

    def _log_resolved(self, incident_id: int | None) -> None:
        if incident_id is not None:
            self._logger.info(
                "Distraction incident %d ended before the cooldown did; no intervention needed.",
                incident_id,
            )

    def _deliver(self, intervention: Intervention) -> None:
        settings = self._engine.settings
        anki_active = self._is_app_active()
        card_audio = self._audio_playing()
        system_available = bool(
            settings.visual
            and settings.system_notifications
            and not anki_active
            and self._notifier is not None
            and self._safely("System notification check", self._notifier.available)
        )
        plan = plan_delivery(
            settings,
            anki_active=anki_active,
            card_audio_playing=card_audio,
            system_notifications_available=system_available,
        )
        text = intervention.text
        channels: list[str] = []
        confirmed = False
        if plan.in_app and self._safely(
            "In-app notification", self._show_in_app, text, IN_APP_DURATION_MS
        ):
            channels.append("in-app")
            confirmed = True
        # A phone-usage reminder is never held for later: it's dropped, not queued.
        defer = plan.defer_in_app and not intervention.nudge
        if plan.system:
            assert self._notifier is not None
            if self._safely("System notification", self._notifier.notify, NOTIFICATION_TITLE, text):
                channels.append("system notification")
                confirmed = True
            elif not intervention.nudge:
                defer = True
        if defer:
            channels.append("held until Anki is active")
        if plan.speak:
            spoken = self._speak(text, intervention.parts)
            channels.append(spoken)
            confirmed = confirmed or spoken == "voice"
        elif settings.voice and card_audio:
            channels.append("voice skipped (card audio playing)")
        if defer:
            self._deferred = _Deferred(
                DEFERRED_PREFIX + text, intervention.session_id, self._clock(), confirmed
            )
        self._report(
            DeliveryReport(
                session_id=intervention.session_id,
                incident_id=intervention.incident_id,
                kind=intervention.kind,
                reminder=intervention.reminder > 0,
                confirmed=confirmed,
                held=defer,
                anki_active=anki_active,
                nudge=intervention.nudge,
            )
        )
        if intervention.nudge:
            self._logger.info(
                "Phone usage reminder in review session %d (%s, %s%s; usage %d s this "
                "session): %s.",
                intervention.session_id,
                intervention.kind,
                intervention.personality,
                ", custom message" if intervention.custom_message else "",
                intervention.phone_usage_seconds or 0,
                ", ".join(channels) or "no delivery channel enabled",
            )
            return
        if intervention.reminder:
            timing = f", reminder {intervention.reminder}"
        elif intervention.after_cooldown:
            timing = ", after cooldown"
        else:
            timing = ""
        self._logger.info(
            "Intervention for distraction incident %d in review session %d "
            "(%s, %s%s, escalation level %d%s; %d this session): %s.",
            intervention.incident_id,
            intervention.session_id,
            intervention.kind,
            intervention.personality,
            ", custom message" if intervention.custom_message else "",
            intervention.escalation_level,
            timing,
            intervention.session_interventions,
            ", ".join(channels) or "no delivery channel enabled",
        )

    def _report(self, report: DeliveryReport | RecapShown) -> None:
        if self._on_delivery is not None:
            self._safely("Delivery report", self._on_delivery, report)

    def _speak(self, text: str, parts: Sequence[SpokenPart]) -> str:
        speaker = self._speaker
        if speaker is None:
            return "voice unavailable"
        if self._safely("Speech state check", speaker.is_speaking):
            return "voice skipped (already speaking)"
        try:
            started = speaker.speak(text, parts=parts)
        except Exception as exc:
            self._logger.warning("Speech failed (%s).", type(exc).__name__)
            return "voice unavailable"
        return "voice" if started else "voice unavailable"

    def _safely[*Ts](self, what: str, fn: Callable[[*Ts], object], *args: *Ts) -> bool:
        """Run a delivery step; ``True`` if it returned a truthy value or ``None``.

        Failures are logged by exception type only, never with message text.
        """
        try:
            result = fn(*args)
        except Exception as exc:
            self._logger.warning("%s failed (%s).", what, type(exc).__name__)
            return False
        return result is None or bool(result)
