"""Review session tracking and distraction detection.

Pure Python with no Anki or Qt imports. Time comes from an injected
monotonic ``clock`` (``time.monotonic`` by default), so tests can drive time
explicitly instead of sleeping.

A *session* is one uninterrupted stretch in Anki's review screen. The
integration layer translates Anki hooks and Qt application-state changes into
calls on :class:`ReviewSessionTracker` and polls it about once a second.

Within a session the tracker:

- follows the phases ``waiting → question → answer → waiting`` and times
  each card (Phase 1);
- locks an inactivity threshold when each phase begins: adaptive per phase
  when enough history exists, otherwise the configured fixed threshold
  (:mod:`.adaptive`);
- detects inactivity and application focus loss and groups their signals
  into incidents (:mod:`.focus`, :mod:`.distraction`);
- pauses the idle clock during legitimate interruptions: Anki dialogs, audio
  playback, and gaps where Anki didn't run our timer (progress dialogs, a busy
  UI thread);
- submits each finished question/answer phase to the adaptive model, flagged
  with anything that might have contaminated it;
- suspends detection during an intentional break (:mod:`.breaks`) and starts
  over with fresh timers when the break ends.

Privacy: card IDs are only compared in memory to recognise duplicate or
repeated events. They never appear in any returned value, so they can't
leak into logs. No card content is ever seen.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from enum import StrEnum

from .adaptive import (
    AdaptiveThresholds,
    ObservationResult,
    PhaseObservation,
    PhaseThreshold,
    ThresholdSource,
)
from .common import TIMED_PHASES, Clock, ReviewPhase
from .distraction import DistractionEvent, DistractionKind, DistractionState, IncidentTracker
from .focus import FocusLossDetector

__all__ = [
    "CardReview",
    "Clock",
    "EndReason",
    "ReviewPhase",
    "ReviewSessionTracker",
    "SessionSummary",
    "describe_summary",
]

DEFAULT_FOCUS_GRACE_SECONDS = 5.0
DEFAULT_MAX_POLL_GAP_SECONDS = 3.0
"""A longer gap between polls means Anki didn't run our ~1 s timer."""


class EndReason(StrEnum):
    LEFT_REVIEW = "left_review"
    PROFILE_CLOSED = "profile_closed"
    RECONFIGURED = "reconfigured"


@dataclass(frozen=True)
class CardReview:
    """Timing for one graded card, measured from when its question appeared."""

    answer_revealed_after: float | None
    """Seconds until the answer was revealed, or ``None`` if never revealed."""
    graded_after: float
    """Seconds until the card was graded."""


@dataclass(frozen=True)
class SessionSummary:
    session_id: int
    end_reason: EndReason
    duration_seconds: float
    card_reviews: tuple[CardReview, ...]
    distraction_incidents: int = 0
    inactivity_signals: int = 0
    focus_loss_signals: int = 0
    phone_signals: int = 0
    observations_recorded: int = 0
    observations_excluded: int = 0

    @property
    def reviews_completed(self) -> int:
        return len(self.card_reviews)

    @property
    def average_seconds_per_card(self) -> float | None:
        if not self.card_reviews:
            return None
        return sum(r.graded_after for r in self.card_reviews) / len(self.card_reviews)


@dataclass
class _ActiveSession:
    session_id: int
    started_at: float
    focus: FocusLossDetector
    phase_threshold: PhaseThreshold
    incidents: IncidentTracker = field(default_factory=IncidentTracker)
    last_activity_at: float = 0.0
    last_poll_at: float = 0.0
    focus_changed_since_poll: bool = False
    inactivity_reported: bool = False
    focus_episode_reported: bool = False
    """A focus-loss signal was emitted for the current absence."""
    external_kinds: set[DistractionKind] = field(default_factory=set)
    """Kinds reported through record_distraction() during the open incident."""
    # Card being reviewed (Phase 1 timing).
    card_id: int | None = None
    card_shown_at: float = 0.0
    answer_shown_at: float | None = None
    card_reviews: list[CardReview] = field(default_factory=list)
    # Current phase.
    phase: ReviewPhase = ReviewPhase.WAITING
    phase_started_at: float = 0.0
    phase_paused_seconds: float = 0.0
    phase_away_seconds: float = 0.0
    phase_interrupted: bool = False
    phase_focus_event: bool = False
    phase_inactivity: bool = False
    phase_on_break: bool = False
    # Legitimate pause (Anki dialog or audio) in progress.
    paused_since: float | None = None
    pause_contaminates: bool = False
    # Adaptive observations.
    observations_recorded: int = 0
    observations_excluded: int = 0


class ReviewSessionTracker:
    """Tracks at most one review session at a time.

    All methods are cheap and non-blocking. Events that don't fit the current
    state (no session, a different card, a repeat of an event already seen)
    are ignored and reported through the return value, so the integration
    layer never has to guard against Anki firing hooks twice.

    Without ``adaptive``, the fixed threshold is always used and no
    observations are collected (the Phase 1 behavior).
    """

    def __init__(
        self,
        inactivity_threshold_seconds: float,
        clock: Clock = time.monotonic,
        *,
        first_session_id: int = 1,
        adaptive: AdaptiveThresholds | None = None,
        focus_grace_seconds: float = DEFAULT_FOCUS_GRACE_SECONDS,
        report_focus_loss: bool = True,
        max_poll_gap_seconds: float = DEFAULT_MAX_POLL_GAP_SECONDS,
    ) -> None:
        if inactivity_threshold_seconds <= 0:
            raise ValueError("inactivity_threshold_seconds must be positive")
        if focus_grace_seconds <= 0:
            raise ValueError("focus_grace_seconds must be positive")
        self._threshold = inactivity_threshold_seconds
        self._clock = clock
        self._adaptive = adaptive
        self._focus_grace = focus_grace_seconds
        self._report_focus_loss = report_focus_loss
        self._max_poll_gap = max_poll_gap_seconds
        self._session: _ActiveSession | None = None
        self._suspended = False
        self._next_session_id = first_session_id
        self._last_observation: ObservationResult | None = None

    # -- Read-only state ----------------------------------------------------

    @property
    def clock(self) -> Clock:
        return self._clock

    @property
    def detection_suspended(self) -> bool:
        """An intentional break is in progress (see :meth:`suspend_detection`)."""
        return self._suspended

    @property
    def inactivity_threshold_seconds(self) -> float:
        """The configured fixed threshold (also the adaptive cold-start fallback)."""
        return self._threshold

    @property
    def focus_grace_seconds(self) -> float:
        return self._focus_grace

    @property
    def adaptive(self) -> AdaptiveThresholds | None:
        return self._adaptive

    @property
    def is_active(self) -> bool:
        return self._session is not None

    @property
    def next_session_id(self) -> int:
        """ID the next session will get; lets a replacement tracker continue numbering."""
        return self._next_session_id

    @property
    def session_id(self) -> int | None:
        return self._session.session_id if self._session else None

    @property
    def phase(self) -> ReviewPhase | None:
        return self._session.phase if self._session else None

    @property
    def current_threshold(self) -> PhaseThreshold | None:
        """The inactivity threshold locked in for the current phase."""
        return self._session.phase_threshold if self._session else None

    @property
    def reviews_completed(self) -> int:
        return len(self._session.card_reviews) if self._session else 0

    @property
    def is_paused(self) -> bool:
        return self._session is not None and self._session.paused_since is not None

    @property
    def is_away(self) -> bool:
        return self._session is not None and self._session.focus.is_away

    @property
    def incident_open(self) -> bool:
        return self._session is not None and self._session.incidents.incident_open

    @property
    def last_observation(self) -> ObservationResult | None:
        """Outcome of the most recently finished question/answer phase."""
        return self._last_observation

    def session_elapsed_seconds(self) -> float | None:
        if self._session is None:
            return None
        return self._clock() - self._session.started_at

    def idle_seconds(self) -> float | None:
        """Seconds without review activity, not counting legitimate pauses."""
        s = self._session
        if s is None:
            return None
        end = s.paused_since if s.paused_since is not None else self._clock()
        return end - s.last_activity_at

    # -- Session lifecycle --------------------------------------------------

    def start_session(self) -> int | None:
        """Start a session. Returns its ID, or ``None`` if one is already active."""
        if self._session is not None:
            return None
        now = self._clock()
        self._session = _ActiveSession(
            session_id=self._next_session_id,
            started_at=now,
            focus=FocusLossDetector(self._focus_grace),
            phase_threshold=self._threshold_for(ReviewPhase.WAITING),
            last_activity_at=now,
            last_poll_at=now,
            phase_started_at=now,
            phase_on_break=self._suspended,
        )
        self._next_session_id += 1
        return self._session.session_id

    def end_session(self, reason: EndReason) -> SessionSummary | None:
        """End the active session. Returns its summary, or ``None`` if none was active.

        A phase still in progress is interrupted, so it isn't observed.
        """
        s = self._session
        if s is None:
            return None
        self._session = None
        return SessionSummary(
            session_id=s.session_id,
            end_reason=reason,
            duration_seconds=self._clock() - s.started_at,
            card_reviews=tuple(s.card_reviews),
            distraction_incidents=s.incidents.incidents,
            inactivity_signals=s.incidents.signals(DistractionKind.INACTIVITY),
            focus_loss_signals=s.incidents.signals(DistractionKind.FOCUS_LOSS),
            phone_signals=s.incidents.signals(DistractionKind.PHONE),
            observations_recorded=s.observations_recorded,
            observations_excluded=s.observations_excluded,
        )

    # -- Review events --------------------------------------------------------

    def question_shown(self, card_id: int) -> bool:
        """Record a question being displayed. Returns ``False`` if ignored.

        Anki re-shows the current card's question in several situations: it
        fetches the first card twice when entering review (verified on
        26.9.4), and redraws the card after an edit or a refresh. Re-showing
        the question of the card still on its question side keeps the phase,
        its locked threshold and its timing. Edits happen in an Anki dialog,
        which already marks the phase interrupted. If the question reappears
        after its answer was revealed, card timing is kept but the new
        question phase is marked interrupted. Any other card starts fresh
        timing; an ungraded previous card (buried, suspended, skipped) is
        dropped without counting as a review or an observation.
        """
        s = self._session
        if s is None:
            return False
        now = self._clock()
        same_card = s.card_id == card_id
        if same_card and s.phase == ReviewPhase.QUESTION:
            self._record_activity(s, now)
            return True
        if same_card and s.phase == ReviewPhase.ANSWER:
            self._begin_phase(s, ReviewPhase.QUESTION, now)
            s.phase_interrupted = True
        else:
            s.card_id = card_id
            s.card_shown_at = now
            s.answer_shown_at = None
            self._begin_phase(s, ReviewPhase.QUESTION, now)
        self._record_activity(s, now)
        return True

    def answer_shown(self, card_id: int) -> bool:
        """Record the answer being revealed. Returns ``False`` if ignored."""
        s = self._session
        if s is None or s.card_id != card_id or s.phase != ReviewPhase.QUESTION:
            return False
        now = self._clock()
        self._finish_phase(s, now)
        if s.answer_shown_at is None:
            s.answer_shown_at = now
        self._begin_phase(s, ReviewPhase.ANSWER, now)
        self._record_activity(s, now)
        return True

    def card_graded(self, card_id: int) -> CardReview | None:
        """Record the current card being graded. Returns ``None`` if ignored.

        Grading straight from the question side is unusual, so that phase is
        not observed.
        """
        s = self._session
        if s is None or s.card_id != card_id or s.phase == ReviewPhase.WAITING:
            return None
        now = self._clock()
        if s.phase == ReviewPhase.ANSWER:
            self._finish_phase(s, now)
        review = CardReview(
            answer_revealed_after=(
                s.answer_shown_at - s.card_shown_at if s.answer_shown_at is not None else None
            ),
            graded_after=now - s.card_shown_at,
        )
        s.card_reviews.append(review)
        self._begin_phase(s, ReviewPhase.WAITING, now)
        self._record_activity(s, now)
        return review

    # -- Application focus ---------------------------------------------------

    def app_deactivated(self) -> None:
        """Anki is no longer the active application (another app took focus)."""
        s = self._session
        if s is None or self._suspended:
            return
        s.focus.lost(self._clock())
        s.focus_changed_since_poll = True

    def app_activated(self) -> float | None:
        """Anki is active again. Returns seconds away, or ``None`` if it wasn't away.

        Returning from a *reported* absence resolves that distraction: the
        focus-loss episode ends, the incident closes and a new idle period
        starts now. Leaving again is therefore a new incident (after the grace
        period), even if no card was graded in between, and coming back is
        never immediately punished as inactivity. A return before the grace
        period changes nothing. If the phone still reports one of the picked
        apps, the incident stays open: that episode ends only when the phone
        says so.
        """
        s = self._session
        if s is None or self._suspended or s.focus.away_since is None:
            return None
        now = self._clock()
        s.phase_away_seconds += now - max(s.focus.away_since, s.phase_started_at)
        s.focus_changed_since_poll = True
        away = s.focus.regained(now)
        if s.focus_episode_reported:
            s.focus_episode_reported = False
            s.last_activity_at = now
            s.inactivity_reported = False
            if DistractionKind.PHONE not in s.external_kinds:
                self._close_incident(s)
        return away

    # -- Periodic checks ------------------------------------------------------

    def poll(
        self, *, in_anki_dialog: bool = False, audio_playing: bool = False
    ) -> list[DistractionEvent]:
        """Run all periodic checks (call about once a second).

        ``in_anki_dialog``: another Anki window (browser, editor, ...) is
        active. This pauses the idle clock and taints the current phase's
        observation. ``audio_playing``: card audio is playing, which pauses the
        idle clock without tainting the observation.
        """
        s = self._session
        if s is None:
            return []
        now = self._clock()
        if self._suspended:
            s.last_poll_at = now
            s.focus_changed_since_poll = False
            return []
        self._absorb_poll_gap(s, now)
        self._update_pause(
            s, now, paused=in_anki_dialog or audio_playing, contaminating=in_anki_dialog
        )
        events = [self.check_focus_loss(), self.check_inactivity()]
        s.last_poll_at = now
        s.focus_changed_since_poll = False
        return [e for e in events if e is not None]

    def check_inactivity(self) -> DistractionEvent | None:
        """Report inactivity once per uninterrupted idle period.

        Returns an event the first time the session has been idle for at
        least the current phase's threshold. Later checks return ``None``
        until review activity resets the idle period. Paused time doesn't
        count as idle.
        """
        s = self._session
        if s is None or self._suspended or s.inactivity_reported or s.paused_since is not None:
            return None
        now = self._clock()
        idle = now - s.last_activity_at
        threshold = s.phase_threshold
        if idle < threshold.seconds:
            return None
        s.inactivity_reported = True
        s.phase_inactivity = True
        return self._signal(
            s, DistractionKind.INACTIVITY, now, idle, threshold.seconds, threshold.source
        )

    def check_focus_loss(self) -> DistractionEvent | None:
        """Report a focus loss once per absence that reaches the grace period."""
        s = self._session
        if s is None or self._suspended:
            return None
        now = self._clock()
        away = s.focus.check(now)
        if away is None:
            return None
        s.phase_focus_event = True
        if not self._report_focus_loss:
            return None
        s.focus_episode_reported = True
        return self._signal(
            s, DistractionKind.FOCUS_LOSS, now, away, self._focus_grace, ThresholdSource.FIXED
        )

    def record_distraction(
        self,
        kind: DistractionKind,
        elapsed_seconds: float,
        threshold_seconds: float,
        threshold_source: ThresholdSource = ThresholdSource.FIXED,
    ) -> DistractionEvent | None:
        """Report a distraction detected elsewhere (the phone companion).

        It joins the open incident if there is one, and stays active until
        :meth:`end_distraction` or until the incident closes. Returns ``None``
        outside a session and during a break.
        """
        s = self._session
        if s is None or self._suspended:
            return None
        event = self._signal(
            s, kind, self._clock(), elapsed_seconds, threshold_seconds, threshold_source
        )
        s.external_kinds.add(kind)  # active until ended or the incident closes
        return event

    def end_distraction(self, kind: DistractionKind) -> bool:
        """An externally reported episode ended (the phone confirmed it, or can no longer tell).

        If no other episode is active, the incident closes, as when the user
        returns to Anki. Returns ``True`` if an active episode ended.
        """
        s = self._session
        if s is None or kind not in s.external_kinds:
            return False
        s.external_kinds.discard(kind)
        state = self.distraction_state()
        if state is not None and not state.active:
            self._close_incident(s)
        return True

    def external_active(self, kind: DistractionKind) -> bool:
        s = self._session
        return s is not None and kind in s.external_kinds

    def distraction_state(self) -> DistractionState | None:
        """Detector episodes in progress right now, or ``None`` outside a session or on a break.

        A focus-loss episode is active from its report until Anki is active
        again. An inactivity episode is active from its report until review
        activity, except while a legitimate pause (Anki dialog, card audio) is
        in progress. Externally recorded kinds stay active until they are ended
        or the incident closes.
        """
        s = self._session
        if s is None or self._suspended:
            return None
        active: list[DistractionKind] = []
        if s.focus_episode_reported and s.focus.is_away:
            active.append(DistractionKind.FOCUS_LOSS)
        if s.inactivity_reported and s.paused_since is None:
            active.append(DistractionKind.INACTIVITY)
        active.extend(sorted(s.external_kinds - set(active)))
        incident = s.incidents.open_incident
        return DistractionState(s.session_id, incident, tuple(active) if incident else ())

    # -- Intentional breaks ---------------------------------------------------

    def suspend_detection(self) -> None:
        """Start an intentional break: detect nothing until :meth:`resume_detection`.

        Applies to the current session and to any session started before the
        break ends. Review events are still followed (card timing, review
        counts), but every phase that overlaps the break is excluded from
        adaptive learning, and an open incident is closed.
        """
        if self._suspended:
            return
        self._suspended = True
        s = self._session
        if s is not None:
            s.phase_on_break = True
            self._close_incident(s)

    def resume_detection(self, *, app_active: bool) -> None:
        """End an intentional break and start detection over from now.

        Idle time and time away accumulated during the break are discarded,
        so the user gets a full threshold (and, if Anki isn't the active
        application, a full grace period) before anything is reported. The
        phase in progress stays excluded from learning because it overlapped
        the break.
        """
        if not self._suspended:
            return
        self._suspended = False
        s = self._session
        if s is None:
            return
        now = self._clock()
        s.last_activity_at = now
        s.inactivity_reported = False
        s.paused_since = None
        s.pause_contaminates = False
        self._close_incident(s)
        s.focus = FocusLossDetector(self._focus_grace)
        s.focus_episode_reported = False
        if not app_active:
            s.focus.lost(now)
        s.last_poll_at = now
        s.focus_changed_since_poll = True

    # -- Internals ----------------------------------------------------------

    def _threshold_for(self, phase: ReviewPhase) -> PhaseThreshold:
        if self._adaptive is None:
            return PhaseThreshold(self._threshold, ThresholdSource.FIXED)
        return self._adaptive.threshold_for(phase, self._threshold)

    def _signal(
        self,
        s: _ActiveSession,
        kind: DistractionKind,
        now: float,
        elapsed: float,
        threshold: float,
        source: ThresholdSource,
    ) -> DistractionEvent:
        incident_id, new_incident = s.incidents.signal(kind)
        return DistractionEvent(
            kind=kind,
            session_id=s.session_id,
            incident_id=incident_id,
            new_incident=new_incident,
            phase=s.phase,
            detected_at=now,
            elapsed_seconds=elapsed,
            threshold_seconds=threshold,
            threshold_source=source,
        )

    def _begin_phase(self, s: _ActiveSession, phase: ReviewPhase, now: float) -> None:
        """Start a phase and lock its threshold so it can't change mid-phase."""
        s.phase = phase
        s.phase_threshold = self._threshold_for(phase)
        s.phase_started_at = now
        s.phase_paused_seconds = 0.0
        s.phase_away_seconds = 0.0
        s.phase_focus_event = False
        s.phase_inactivity = False
        s.phase_on_break = self._suspended
        s.phase_interrupted = s.paused_since is not None and s.pause_contaminates
        if s.paused_since is not None:
            s.paused_since = now  # pause time so far belonged to the previous phase

    def _finish_phase(self, s: _ActiveSession, now: float) -> None:
        """Submit the current question/answer phase to the adaptive model."""
        if self._adaptive is None or s.phase not in TIMED_PHASES:
            return
        current_pause = now - s.paused_since if s.paused_since is not None else 0.0
        active = (now - s.phase_started_at) - s.phase_paused_seconds - current_pause
        away = s.phase_away_seconds
        if s.focus.away_since is not None:
            away += now - max(s.focus.away_since, s.phase_started_at)
        result = self._adaptive.submit(
            PhaseObservation(
                phase=s.phase,
                seconds=active,
                threshold=s.phase_threshold,
                focus_lost=s.phase_focus_event or away >= self._focus_grace,
                interrupted=s.phase_interrupted,
                inactivity_detected=s.phase_inactivity,
                on_break=s.phase_on_break,
            )
        )
        self._last_observation = result
        if result.outcome.recorded:
            s.observations_recorded += 1
        else:
            s.observations_excluded += 1

    @classmethod
    def _record_activity(cls, s: _ActiveSession, now: float) -> None:
        s.last_activity_at = now
        if s.paused_since is not None:
            s.phase_paused_seconds += now - s.paused_since
            s.paused_since = now
        s.inactivity_reported = False
        # Review activity closes the incident, unless the user is away from Anki or
        # the phone still reports one of the picked apps in front (which ends only
        # when the phone says so).
        if not s.focus.is_away and DistractionKind.PHONE not in s.external_kinds:
            cls._close_incident(s)

    @staticmethod
    def _close_incident(s: _ActiveSession) -> None:
        s.incidents.close()
        s.external_kinds.clear()

    @staticmethod
    def _update_pause(s: _ActiveSession, now: float, *, paused: bool, contaminating: bool) -> None:
        if paused:
            if s.paused_since is None:
                s.paused_since = now
            s.pause_contaminates = contaminating
            if contaminating:
                s.phase_interrupted = True
        elif s.paused_since is not None:
            segment = now - s.paused_since
            s.last_activity_at += segment  # paused time doesn't count as idle
            s.phase_paused_seconds += segment
            s.paused_since = None
            s.pause_contaminates = False

    def _absorb_poll_gap(self, s: _ActiveSession, now: float) -> None:
        """Don't blame the user for time Anki spent not running our timer.

        Anki skips repeating add-on timers while a progress dialog is shown,
        and nothing runs while the UI thread is busy. A gap far longer than
        the poll interval therefore means Anki was busy, not the user idle:
        the gap is excluded from idle time and the phase is marked
        interrupted. Gaps around focus changes are left alone, because while
        Anki is in the background, macOS may throttle timers (App Nap) and
        that time away is real.
        """
        gap = now - s.last_poll_at
        if (
            gap <= self._max_poll_gap
            or s.paused_since is not None
            or s.focus.is_away
            or s.focus_changed_since_poll
        ):
            return
        s.last_activity_at += min(gap, now - s.last_activity_at)
        s.phase_paused_seconds += min(gap, now - s.phase_started_at)
        s.phase_interrupted = True


def describe_summary(summary: SessionSummary) -> str:
    """One-line, content-free description of a finished session for logs."""
    average = summary.average_seconds_per_card
    average_text = f", avg {average:.1f} s/card" if average is not None else ""
    return (
        f"Review session {summary.session_id} ended ({summary.end_reason}): "
        f"{summary.reviews_completed} review(s) in {_format_duration(summary.duration_seconds)}"
        f"{average_text}, {summary.distraction_incidents} distraction incident(s) "
        f"(inactivity signals {summary.inactivity_signals}, "
        f"focus-loss signals {summary.focus_loss_signals}"
        f"{f', phone signals {summary.phone_signals}' if summary.phone_signals else ''}), "
        f"timing observations {summary.observations_recorded} recorded / "
        f"{summary.observations_excluded} excluded."
    )


def _format_duration(seconds: float) -> str:
    total = round(seconds)
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"
