"""Decides whether and how to intervene while the user is distracted.

The engine is **level-triggered**: about once a second it is shown the
tracker's current :class:`~.distraction.DistractionState` (which detector
episodes are active, and which incident they belong to) and decides whether
to intervene *now*. It never queues messages. Text is composed at the moment
of delivery, for the distraction that is active at that moment.

- **One first intervention per incident.** Overlapping detectors (a focus
  loss followed by inactivity in the same absence) share an incident, so
  they produce one intervention.
- **Global cooldown with recovery.** After any intervention, nothing is
  delivered for ``cooldown_seconds`` (default 30 s), whatever the kind. An
  incident that opens during the cooldown waits. When the cooldown ends,
  it is reconsidered against the *current* state: if a detector episode is
  still active, it gets its intervention then; if the incident has resolved
  (review activity, returning to Anki, session end, break), nothing is
  delivered.
- **Persistent reminders (optional, off by default).** While an incident's
  episodes stay active after its intervention, another one is delivered
  every ``reminder_interval_seconds`` (default 30 s), never inside the
  cooldown. Reminders use "still ..." messages and stop as soon as the
  distraction resolves.
- **Escalation (optional).** Counts *incidents* (not interventions) in the
  current review session: level 1, 2, then 3 for the third and later.
  Reminders don't add to it. It never changes the personality.
- **Phone usage nudges (iPhone, Phase 6C).** A cumulative-use threshold is
  a point event, not an incident: :meth:`InterventionEngine.nudge` delivers
  one message only if no incident is open and the cooldown isn't running,
  and otherwise drops it (never queued). It shares and restarts the global
  cooldown, so phone and desktop never produce two messages close together,
  and it doesn't count toward escalation.
- **Delivery plan.** :func:`plan_delivery` picks channels from settings and
  the current state. Integration only executes the plan.

State that should survive reconfiguration (the cooldown timestamp, the
session's escalation count) lives in :class:`InterventionMemory`, which the
integration layer keeps alongside the timing history and hands to each new
engine. Time comes from an injected monotonic clock; nothing here touches
Anki or Qt.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, fields
from enum import StrEnum

from .common import Clock
from .distraction import DistractionKind, DistractionState
from .messages import MAX_ESCALATION_LEVEL, MessagePicker, Personality, SpokenPart

DEFAULT_COOLDOWN_SECONDS = 30.0
DEFAULT_REMINDER_INTERVAL_SECONDS = 30.0
MIN_REMINDER_INTERVAL_SECONDS = 10.0


@dataclass(frozen=True)
class InterventionSettings:
    enabled: bool = True
    cooldown_seconds: float = DEFAULT_COOLDOWN_SECONDS
    escalation: bool = False
    persistent_reminders: bool = False
    reminder_interval_seconds: float = DEFAULT_REMINDER_INTERVAL_SECONDS
    visual: bool = True
    """In-app notification while Anki is the active application."""
    system_notifications: bool = False
    """OS notification while Anki is in the background."""
    voice: bool = False

    def __post_init__(self) -> None:
        if not math.isfinite(self.cooldown_seconds) or self.cooldown_seconds < 0:
            raise ValueError("cooldown_seconds must be a finite, non-negative number")
        if (
            not math.isfinite(self.reminder_interval_seconds)
            or self.reminder_interval_seconds < MIN_REMINDER_INTERVAL_SECONDS
        ):
            raise ValueError(
                f"reminder_interval_seconds must be at least {MIN_REMINDER_INTERVAL_SECONDS:g}"
            )


@dataclass
class InterventionMemory:
    """Intervention state that outlives an engine (and so survives reconfiguration).

    Cleared by :meth:`reset` on profile close and when the add-on or its
    interventions are disabled. Session fields are cleared when a review
    session ends, unless it ended only because the config was saved and
    review continues (``carry_over``).
    """

    last_intervention_at: float | None = None
    """Global: drives the cooldown across kinds and sessions."""
    session_id: int | None = None
    session_incidents: int = 0
    """Incidents seen this review session (drives escalation)."""
    session_interventions: int = 0
    """Interventions delivered this review session (first ones and reminders)."""
    incident_id: int | None = None
    incident_interventions: int = 0
    incident_last_intervention_at: float | None = None
    incident_waiting: bool = False
    """The incident's first intervention was held back by the cooldown."""
    carry_over: bool = False
    """The last session ended by reconfiguration; the next one continues its counts."""
    carried: tuple[int, float | None] | None = None
    """The incident open when the last session ended by reconfiguration, if it had a
    message: its intervention count and last intervention time. A phone episode handed
    to the new session continues it (:meth:`InterventionEngine.continue_incident`)."""

    def reset(self) -> None:
        for f in fields(self):
            setattr(self, f.name, f.default)

    def clear_incident(self) -> int | None:
        """Forget the current incident. Returns its ID if it never got an intervention
        although it was waiting for the cooldown (for diagnostics)."""
        unaddressed = (
            self.incident_id if self.incident_waiting and self.incident_interventions == 0 else None
        )
        self.incident_id = None
        self.incident_interventions = 0
        self.incident_last_intervention_at = None
        self.incident_waiting = False
        return unaddressed


class InterventionOutcome(StrEnum):
    INTERVENE = "intervene"
    DROPPED = "dropped"
    """A phone usage nudge wasn't delivered (incident open, cooldown, break); never queued."""
    COOLDOWN = "cooldown"
    """A new incident has to wait for the cooldown (reported once per incident)."""
    WAIT = "wait"
    """Nothing to deliver this tick."""
    DISABLED = "disabled"


@dataclass(frozen=True)
class Intervention:
    kind: DistractionKind
    """The distraction active at delivery time (focus loss preferred)."""
    session_id: int
    incident_id: int
    incident_count: int
    """Distraction incidents so far in this review session, including this one."""
    escalation_level: int
    personality: Personality
    text: str
    custom_message: bool
    """``text`` is based on a user-provided message; never log it."""
    reminder: int = 0
    """0 for the incident's first intervention, n for its n-th reminder."""
    after_cooldown: bool = False
    """The first intervention was held back by the cooldown and delivered when it ended."""
    session_interventions: int = 1
    """Interventions delivered this review session, including this one."""
    parts: tuple[SpokenPart, ...] = ()
    """``text`` in spoken pieces, so the voice channel can use recordings."""
    phone_usage_seconds: int | None = None
    """Set for an iPhone usage nudge: the cumulative-use threshold reached. A nudge has
    no incident (``incident_id`` is 0) and gets no response-time sample."""

    @property
    def nudge(self) -> bool:
        return self.phone_usage_seconds is not None


@dataclass(frozen=True)
class InterventionDecision:
    outcome: InterventionOutcome
    intervention: Intervention | None = None
    cooldown_remaining: float = 0.0
    incident_id: int | None = None
    """For ``COOLDOWN``: the incident that waits."""
    resolved_unaddressed: int | None = None
    """An incident that waited for the cooldown but resolved first (no intervention)."""


class InterventionEngine:
    def __init__(
        self,
        settings: InterventionSettings,
        messages: MessagePicker,
        clock: Clock,
        memory: InterventionMemory | None = None,
    ) -> None:
        self._settings = settings
        self._messages = messages
        self._clock = clock
        self._memory = memory if memory is not None else InterventionMemory()

    @property
    def settings(self) -> InterventionSettings:
        return self._settings

    @property
    def memory(self) -> InterventionMemory:
        return self._memory

    @property
    def personality(self) -> Personality:
        return self._messages.personality

    @property
    def session_incidents(self) -> int:
        return self._memory.session_incidents

    def cooldown_remaining(self) -> float:
        last = self._memory.last_intervention_at
        if last is None:
            return 0.0
        return max(0.0, self._settings.cooldown_seconds - (self._clock() - last))

    def evaluate(self, state: DistractionState | None) -> InterventionDecision:
        """Decide what to do now. Call about once a second.

        ``state`` is ``None`` outside a review session and during a break.
        """
        if not self._settings.enabled:
            return InterventionDecision(InterventionOutcome.DISABLED)
        m = self._memory
        if state is None:
            return InterventionDecision(
                InterventionOutcome.WAIT, resolved_unaddressed=m.clear_incident()
            )
        resolved = self._sync(state)
        if m.incident_id is None or not state.distracted:
            return InterventionDecision(InterventionOutcome.WAIT, resolved_unaddressed=resolved)
        kind = preferred_kind(state.active)
        remaining = self.cooldown_remaining()
        if m.incident_interventions == 0:
            if remaining > 0:
                if m.incident_waiting:
                    return InterventionDecision(InterventionOutcome.WAIT)
                m.incident_waiting = True
                return InterventionDecision(
                    InterventionOutcome.COOLDOWN,
                    cooldown_remaining=remaining,
                    incident_id=m.incident_id,
                    resolved_unaddressed=resolved,
                )
            return self._intervene(state, kind, reminder=False, resolved=resolved)
        if not self._settings.persistent_reminders or remaining > 0:
            return InterventionDecision(InterventionOutcome.WAIT)
        assert m.incident_last_intervention_at is not None
        due = m.incident_last_intervention_at + self._settings.reminder_interval_seconds
        if self._clock() < due:
            return InterventionDecision(InterventionOutcome.WAIT)
        return self._intervene(state, kind, reminder=True, resolved=resolved)

    def nudge(self, state: DistractionState | None, used_seconds: int) -> InterventionDecision:
        """An iPhone usage threshold was reached: remind once now, or drop it.

        Dropped (never queued) outside a session, on a break, while an incident
        is open (it has, or will get, its own message) or during the cooldown.
        """
        if not self._settings.enabled:
            return InterventionDecision(InterventionOutcome.DISABLED)
        if state is None:
            return InterventionDecision(InterventionOutcome.DROPPED)
        resolved = self._sync(state)
        remaining = self.cooldown_remaining()
        if state.incident_id is not None or remaining > 0:
            return InterventionDecision(
                InterventionOutcome.DROPPED,
                cooldown_remaining=remaining,
                incident_id=state.incident_id,
                resolved_unaddressed=resolved,
            )
        m = self._memory
        message = self._messages.compose_usage(used_seconds)
        m.last_intervention_at = self._clock()
        return InterventionDecision(
            InterventionOutcome.INTERVENE,
            Intervention(
                kind=DistractionKind.PHONE,
                session_id=state.session_id,
                incident_id=0,
                incident_count=m.session_incidents,
                escalation_level=1,
                personality=self._messages.personality,
                text=message.text,
                custom_message=message.custom,
                session_interventions=m.session_interventions,
                parts=message.parts,
                phone_usage_seconds=used_seconds,
            ),
            resolved_unaddressed=resolved,
        )

    def end_session(self, *, carry_over: bool = False) -> int | None:
        """The review session ended. Returns an incident that resolved unaddressed.

        ``carry_over``: the session ended only because the config was saved
        and review continues in a new session, which keeps the escalation and
        intervention counts. The cooldown is global and always kept.
        """
        m = self._memory
        m.carried = (
            (m.incident_interventions, m.incident_last_intervention_at)
            if carry_over and m.incident_id is not None and m.incident_interventions > 0
            else None
        )
        resolved = m.clear_incident()
        m.session_id = None
        if not carry_over:
            m.session_incidents = 0
            m.session_interventions = 0
        m.carry_over = carry_over
        return resolved

    def continue_incident(self, state: DistractionState | None) -> None:
        """A phone episode open across a settings restart was handed to the new session.

        If the incident it belonged to already had its message, the new session's
        incident continues it: no second first message and no extra escalation step;
        reminders (if on) keep their schedule. Call right after recording the episode.
        """
        m = self._memory
        carried, m.carried = m.carried, None
        if carried is None or state is None or state.incident_id is None:
            return
        self._sync(state)
        if m.incident_id != state.incident_id or m.incident_interventions:
            return
        m.session_incidents = max(0, m.session_incidents - 1)  # the same incident, not a new one
        m.incident_interventions, m.incident_last_intervention_at = carried

    # -- Internals ----------------------------------------------------------

    def _sync(self, state: DistractionState) -> int | None:
        m = self._memory
        resolved = None
        if state.session_id != m.session_id:
            resolved = m.clear_incident()
            if not (m.session_id is None and m.carry_over):
                m.session_incidents = 0
                m.session_interventions = 0
            m.session_id = state.session_id
            m.carry_over = False
        if state.incident_id != m.incident_id:
            resolved = m.clear_incident() or resolved
            if state.incident_id is not None:
                m.incident_id = state.incident_id
                m.session_incidents += 1
        return resolved

    def _intervene(
        self,
        state: DistractionState,
        kind: DistractionKind,
        *,
        reminder: bool,
        resolved: int | None,
    ) -> InterventionDecision:
        m = self._memory
        assert m.incident_id is not None
        level = min(m.session_incidents, MAX_ESCALATION_LEVEL) if self._settings.escalation else 1
        if reminder:
            message = self._messages.compose_reminder(kind)
        else:
            message = self._messages.compose(
                kind, escalation_level=level, count=m.session_incidents
            )
        now = self._clock()
        after_cooldown = m.incident_waiting and not reminder
        m.last_intervention_at = now
        m.incident_last_intervention_at = now
        m.incident_interventions += 1
        m.session_interventions += 1
        m.incident_waiting = False
        return InterventionDecision(
            InterventionOutcome.INTERVENE,
            Intervention(
                kind=kind,
                session_id=state.session_id,
                incident_id=m.incident_id,
                incident_count=m.session_incidents,
                escalation_level=level,
                personality=self._messages.personality,
                text=message.text,
                custom_message=message.custom,
                reminder=m.incident_interventions - 1,
                after_cooldown=after_cooldown,
                session_interventions=m.session_interventions,
                parts=message.parts,
            ),
            resolved_unaddressed=resolved,
        )


def preferred_kind(active: tuple[DistractionKind, ...]) -> DistractionKind:
    """The kind a message is about when several episodes overlap: the most specific first
    (phone use, then switching away, then inactivity)."""
    for kind in (DistractionKind.PHONE, DistractionKind.FOCUS_LOSS):
        if kind in active:
            return kind
    return active[0]


@dataclass(frozen=True)
class DeliveryPlan:
    in_app: bool = False
    """Show inside Anki now."""
    system: bool = False
    """Try an OS notification now (Anki is in the background)."""
    defer_in_app: bool = False
    """Show inside Anki when it next becomes active (system notification not used)."""
    speak: bool = False

    @property
    def visual(self) -> bool:
        return self.in_app or self.system or self.defer_in_app


def plan_delivery(
    settings: InterventionSettings,
    *,
    anki_active: bool,
    card_audio_playing: bool,
    system_notifications_available: bool,
) -> DeliveryPlan:
    """Choose delivery channels for one intervention.

    Visual: in-app while Anki is the active application. In the background,
    an OS notification if enabled and available, otherwise the message waits
    (one slot, replaced by newer ones) and is shown when Anki is active again.
    Speech is skipped while card audio plays, so the two never overlap.
    """
    in_app = settings.visual and anki_active
    system = (
        settings.visual
        and not anki_active
        and settings.system_notifications
        and system_notifications_available
    )
    return DeliveryPlan(
        in_app=in_app,
        system=system,
        defer_in_app=settings.visual and not anki_active and not system,
        speak=settings.voice and not card_audio_playing,
    )
