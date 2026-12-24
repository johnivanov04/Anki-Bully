"""Unified distraction events and incident grouping.

Detectors (inactivity, application focus loss and, with the optional phone
companion, phone use reported by a paired Android phone) emit *signals*.
Signals that occur during the same distraction period belong to one
*incident*: an incident opens with the first signal and closes when the
user resumes review activity in Anki (or, for a phone episode, when the
phone reports it ended and nothing else is active). Every signal is still reported, so
diagnostics keep the full picture, but only the first carries
``new_incident=True``. Consumers that act on distractions (future
interventions) should react to new incidents only, so one incident is never
acted on twice.

Three things are kept apart:

- A **detector episode** is one uninterrupted condition seen by one
  detector: a focus-loss episode lasts from the report (after the grace
  period) until Anki is active again; an inactivity episode lasts from the
  report until review activity (or until a reported absence ends, see
  :class:`~.session.ReviewSessionTracker`).
- An **incident** groups episodes that overlap in time into one distraction
  period. It is what session summaries and escalation count.
- An **intervention** is a message the add-on delivers. An incident gets at
  most one first intervention, plus optional reminders while its episodes
  are still active (:mod:`.interventions`).

Events carry no card, note, deck or application information.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from enum import StrEnum

from .adaptive import ThresholdSource
from .common import ReviewPhase


class DistractionKind(StrEnum):
    INACTIVITY = "inactivity"
    """No review activity for longer than the phase's threshold."""
    FOCUS_LOSS = "focus_loss"
    """Anki stopped being the active application for longer than the grace period."""
    PHONE = "phone"
    """A paired Android phone reported one of the apps its owner picked in the foreground
    (Phase 6C). An episode lasts until the phone reports it ended, the screen went off,
    or monitoring became unavailable. iPhone usage thresholds are never episodes."""


@dataclass(frozen=True)
class DistractionEvent:
    kind: DistractionKind
    session_id: int
    incident_id: int
    """Numbered per session; shared by all signals of one distraction period."""
    new_incident: bool
    """``True`` for the signal that opened the incident."""
    phase: ReviewPhase
    detected_at: float
    """Monotonic clock reading when detected."""
    elapsed_seconds: float
    """Idle time (inactivity) or time away (focus loss) at detection."""
    threshold_seconds: float
    """Inactivity threshold or focus-loss grace period that was exceeded."""
    threshold_source: ThresholdSource


@dataclass(frozen=True)
class DistractionState:
    """What is distracting the user right now, for level-triggered interventions."""

    session_id: int
    incident_id: int | None
    """The open incident, if any."""
    active: tuple[DistractionKind, ...]
    """Detector episodes in progress (reported and not yet resolved)."""

    @property
    def distracted(self) -> bool:
        return self.incident_id is not None and bool(self.active)


class IncidentTracker:
    """Groups signals into incidents within one review session."""

    def __init__(self) -> None:
        self._open_incident: int | None = None
        self._incidents = 0
        self._signals: Counter[DistractionKind] = Counter()

    @property
    def incident_open(self) -> bool:
        return self._open_incident is not None

    @property
    def open_incident(self) -> int | None:
        return self._open_incident

    @property
    def incidents(self) -> int:
        return self._incidents

    def signals(self, kind: DistractionKind) -> int:
        return self._signals[kind]

    def signal(self, kind: DistractionKind) -> tuple[int, bool]:
        """Register a signal. Returns ``(incident_id, new_incident)``."""
        self._signals[kind] += 1
        if self._open_incident is not None:
            return self._open_incident, False
        self._incidents += 1
        self._open_incident = self._incidents
        return self._open_incident, True

    def close(self) -> None:
        """The user resumed reviewing; the next signal starts a new incident."""
        self._open_incident = None
