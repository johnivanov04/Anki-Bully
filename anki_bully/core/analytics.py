"""Session records for local focus analytics (pure Python).

Implements the measurement contract in ``docs/ANALYTICS.md``. A
:class:`SessionRecorder` follows one review session (continuing across
configuration restarts) and produces immutable :class:`SessionRecord`
snapshots for storage. It never touches the tracker, the intervention engine
or Anki: the integration layer feeds it observations.

Time accounting: every interval between two observations goes to exactly one
:class:`Category` (the one observed at the interval's start), so the
categories always add up to the session's total duration. Durations come
from the monotonic clock. The wall clock is read once per record, for its
local calendar date.

Phone companion metrics (Phase 6C) are separate and never change the five
categories: monitored time is a subset of eligible time, Android phone use
is distraction time attributed to the phone, and iPhone usage thresholds
are bare counts with no duration (docs/ANALYTICS.md, Phone companion).

Records hold timings, counts, a date and fixed labels only: no card IDs,
card content, deck names, application names or message text.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum

from .distraction import DistractionEvent, DistractionKind

MAX_OBSERVATION_GAP_SECONDS = 3.0
"""Longer gaps between observations mean Anki didn't run the add-on's timer
(the same rule as the tracker's poll-gap detection)."""
MIN_SAVED_SECONDS = 10.0
"""Shorter records with no review, incident or intervention aren't saved."""


class Category(StrEnum):
    FOCUSED = "focused"
    """Estimated focus: eligible study time without a detected distraction."""
    DISTRACTED = "distracted"
    """A detector episode of an open incident is active."""
    BREAK = "break"
    EXCLUDED = "excluded"
    """One of Anki's own windows is in front."""
    UNOBSERVABLE = "unobservable"
    """Anki didn't run the add-on's timer."""


class SessionStatus(StrEnum):
    IN_PROGRESS = "in_progress"
    COMPLETE = "complete"
    INCOMPLETE = "incomplete"


class ReviewActivity(StrEnum):
    QUESTION = "question"
    ANSWER = "answer"
    GRADE = "grade"

    @property
    def resumes(self) -> bool:
        """A user action that counts as resuming review (questions appear on their own)."""
        return self is not ReviewActivity.QUESTION


class ResponseOutcome(StrEnum):
    RESUMED = "resumed"
    SUPERSEDED = "superseded"
    BREAK = "break"
    SESSION_ENDED = "session_ended"


@dataclass(frozen=True)
class Observation:
    """The session's state at one moment, as far as analytics are concerned."""

    on_break: bool = False
    distracted_by: tuple[DistractionKind, ...] = ()
    """Active detector episodes of an open incident (empty when not distracted)."""
    in_anki_dialog: bool = False
    phone_monitored: bool = False
    """A paired Android phone confirms it can observe phone use (monitoring active, or
    the screen confirmed off). Unknown or unavailable monitoring is ``False``."""

    @property
    def category(self) -> Category:
        if self.on_break:
            return Category.BREAK
        if self.distracted_by:
            return Category.DISTRACTED
        if self.in_anki_dialog:
            return Category.EXCLUDED
        return Category.FOCUSED

    @property
    def kind(self) -> DistractionKind | None:
        """The detector distraction time is attributed to: phone use, then switching away,
        then inactivity (sessions without a phone are attributed as before)."""
        if not self.distracted_by:
            return None
        for kind in (DistractionKind.PHONE, DistractionKind.FOCUS_LOSS):
            if kind in self.distracted_by:
                return kind
        return self.distracted_by[0]


@dataclass(frozen=True)
class DeliveryReport:
    """What happened when the dispatcher delivered one intervention (never its text)."""

    session_id: int
    incident_id: int
    kind: DistractionKind
    reminder: bool
    confirmed: bool
    """A channel confirmed delivery now: in-app notice shown, OS accepted it, or speech started."""
    held: bool
    """The in-app notice is held until Anki is active again."""
    anki_active: bool
    nudge: bool = False
    """An iPhone usage nudge: counted on its own, never as an intervention or a sample."""


@dataclass(frozen=True)
class RecapShown:
    """A held notice was shown when Anki became active again."""

    session_id: int
    first_confirmation: bool
    """No other channel had delivered that intervention."""


@dataclass(frozen=True)
class ResponseRecord:
    kind: DistractionKind
    outcome: ResponseOutcome
    was_away: bool
    """Anki wasn't the active application when the message was delivered."""
    resume_seconds: float | None = None
    return_seconds: float | None = None


@dataclass(frozen=True)
class SessionRecord:
    local_date: date
    status: SessionStatus
    end_reason: str | None
    total_seconds: float
    seconds: dict[Category, float]
    distracted_by_kind: dict[DistractionKind, float]
    longest_focus_seconds: float
    review_attempts: int
    incidents: int
    episodes: dict[DistractionKind, int]
    interventions: int
    reminders: int
    interventions_confirmed: int
    responses: tuple[ResponseRecord, ...] = field(default_factory=tuple)
    phone_monitored_seconds: float = 0.0
    """Eligible time during which a paired Android phone confirmed monitoring."""
    phone_thresholds: int = 0
    """iPhone cumulative-usage thresholds reached (point events, no duration)."""
    phone_max_used_seconds: int = 0
    """The largest of those thresholds (cumulative use of the picked apps)."""
    phone_nudges: int = 0
    """Messages delivered for iPhone thresholds (not counted in ``interventions``)."""

    def time(self, category: Category) -> float:
        return self.seconds.get(category, 0.0)

    @property
    def eligible_seconds(self) -> float:
        return self.time(Category.FOCUSED) + self.time(Category.DISTRACTED)

    @property
    def worth_saving(self) -> bool:
        return bool(
            self.review_attempts
            or self.incidents
            or self.interventions
            or self.phone_thresholds
            or self.total_seconds >= MIN_SAVED_SECONDS
        )


@dataclass
class _Pending:
    key: int
    kind: DistractionKind
    started_at: float
    was_away: bool
    return_seconds: float | None = None


class SessionRecorder:
    """Accounts one record's time and counts. Every method is O(1) and never raises
    for out-of-order input (it's ignored)."""

    def __init__(self, now: float, local_date: date, observation: Observation) -> None:
        self.local_date = local_date
        self._started = now
        self._last = now
        self._observation = observation
        self._seconds: defaultdict[Category, float] = defaultdict(float)
        self._by_kind: defaultdict[DistractionKind, float] = defaultdict(float)
        self._streak = 0.0
        self._longest = 0.0
        self._attempts = 0
        self._incidents = 0
        self._episodes: Counter[DistractionKind] = Counter()
        self._interventions = 0
        self._reminders = 0
        self._confirmed = 0
        self._phone_monitored = 0.0
        self._phone_thresholds = 0
        self._phone_max_used = 0
        self._phone_nudges = 0
        self._responses: list[ResponseRecord] = []
        self._pending: _Pending | None = None
        self._keys: dict[tuple[int, int], int] = {}
        """Tracker (session, incident) → this record's incident number."""
        self._carry: int | None = None
        """An incident open at a configuration restart, until review or return to Anki."""
        self._carry_kinds: set[DistractionKind] = set()
        """Its episodes active at the restart, not yet detected again."""
        self._sampled: set[int] = set()

    # -- Time ---------------------------------------------------------------------------

    @property
    def observation(self) -> Observation:
        return self._observation

    def observe(self, now: float, observation: Observation) -> None:
        self._account(now)
        self._observation = observation

    def _account(self, now: float) -> None:
        elapsed = now - self._last
        if not math.isfinite(elapsed) or elapsed <= 0:
            return  # monotonic time never goes back; ignore anything odd
        self._last = now
        current = self._observation
        category = current.category
        if elapsed > MAX_OBSERVATION_GAP_SECONDS and not (
            category is Category.BREAK or DistractionKind.FOCUS_LOSS in current.distracted_by
        ):
            category = Category.UNOBSERVABLE
        self._seconds[category] += elapsed
        if current.phone_monitored and category in (Category.FOCUSED, Category.DISTRACTED):
            self._phone_monitored += elapsed
        if category is Category.DISTRACTED:
            kind = current.kind
            assert kind is not None
            self._by_kind[kind] += elapsed
        if category is Category.FOCUSED:
            self._streak += elapsed
            self._longest = max(self._longest, self._streak)
        else:
            self._streak = 0.0

    # -- Events --------------------------------------------------------------------------

    def distraction(self, event: DistractionEvent) -> None:
        key = (event.session_id, event.incident_id)
        if event.new_incident:
            if self._carry is not None:
                self._keys[key] = self._carry  # the same distraction, detected again
            else:
                self._incidents += 1
                self._keys[key] = self._incidents
        elif key not in self._keys:
            return  # an incident that began before this record (analytics turned on)
        if self._keys[key] == self._carry and event.kind in self._carry_kinds:
            self._carry_kinds.discard(event.kind)  # an episode that was already counted
            return
        self._episodes[event.kind] += 1

    def review_activity(self, now: float, activity: ReviewActivity) -> None:
        self._clear_carry()
        if activity is ReviewActivity.GRADE:
            self._attempts += 1
        pending = self._pending
        if pending is not None and activity.resumes:
            self._finish(pending, ResponseOutcome.RESUMED, now - pending.started_at)

    def app_activated(self, now: float) -> None:
        self._clear_carry()
        pending = self._pending
        if pending is not None and pending.was_away and pending.return_seconds is None:
            pending.return_seconds = now - pending.started_at

    def break_started(self) -> None:
        self._clear_carry()
        if self._pending is not None:
            self._finish(self._pending, ResponseOutcome.BREAK)

    def phone_usage(self, used_seconds: int) -> None:
        """An iPhone usage threshold was reached this session (the hub deduplicates)."""
        self._phone_thresholds += 1
        self._phone_max_used = max(self._phone_max_used, used_seconds)

    def delivery(self, now: float, report: DeliveryReport) -> None:
        if report.nudge:
            self._phone_nudges += 1
            return
        self._interventions += 1
        self._reminders += report.reminder
        if not report.confirmed:
            return
        self._confirmed += 1
        key = self._keys.get((report.session_id, report.incident_id))
        if key is None:
            return  # not an incident this record saw begin
        pending = self._pending
        if pending is not None:
            if pending.key == key:
                return  # a reminder or repeat for the same incident: one sample per incident
            self._finish(pending, ResponseOutcome.SUPERSEDED)
        if key in self._sampled:
            return  # defensive: incidents run one after another, so this can't recur
        self._sampled.add(key)
        self._pending = _Pending(key, report.kind, now, was_away=not report.anki_active)

    def recap_shown(self, report: RecapShown) -> None:
        if report.first_confirmation:
            self._confirmed += 1

    # -- Configuration restarts -----------------------------------------------------------

    def suspend_for_restart(self, now: float) -> None:
        """The tracker's session ended only because settings changed; review continues."""
        self._account(now)
        if self._observation.category is Category.DISTRACTED and self._incidents:
            self._carry = self._incidents  # incidents run one after another: the last is open
            self._carry_kinds = set(self._observation.distracted_by)

    def resume_after_restart(self, now: float, observation: Observation) -> None:
        self.observe(now, observation)

    def _clear_carry(self) -> None:
        self._carry = None
        self._carry_kinds = set()

    # -- Output ------------------------------------------------------------------------------

    def snapshot(self, now: float) -> SessionRecord:
        """The record so far, for a checkpoint (status ``in_progress``)."""
        self._account(now)
        return self._record(SessionStatus.IN_PROGRESS, None)

    def finish(self, now: float, end_reason: str) -> SessionRecord:
        """End the record. An open response sample ends as ``session_ended``."""
        self._account(now)
        if self._pending is not None:
            self._finish(self._pending, ResponseOutcome.SESSION_ENDED)
        return self._record(SessionStatus.COMPLETE, end_reason)

    def _finish(
        self, pending: _Pending, outcome: ResponseOutcome, resume: float | None = None
    ) -> None:
        self._responses.append(
            ResponseRecord(
                kind=pending.kind,
                outcome=outcome,
                was_away=pending.was_away,
                resume_seconds=resume,
                return_seconds=pending.return_seconds,
            )
        )
        self._pending = None

    def _record(self, status: SessionStatus, end_reason: str | None) -> SessionRecord:
        return SessionRecord(
            local_date=self.local_date,
            status=status,
            end_reason=end_reason,
            total_seconds=self._last - self._started,
            seconds=dict(self._seconds),
            distracted_by_kind=dict(self._by_kind),
            longest_focus_seconds=self._longest,
            review_attempts=self._attempts,
            incidents=self._incidents,
            episodes=dict(self._episodes),
            interventions=self._interventions,
            reminders=self._reminders,
            interventions_confirmed=self._confirmed,
            responses=tuple(self._responses),
            phone_monitored_seconds=self._phone_monitored,
            phone_thresholds=self._phone_thresholds,
            phone_max_used_seconds=self._phone_max_used,
            phone_nudges=self._phone_nudges,
        )
