"""Aggregates saved session records into the Focus Report (pure Python).

Follows ``docs/ANALYTICS.md``: totals are sums over session records, rates
are computed from summed numerators and denominators, comparisons cover
rates only and need enough eligible time in both periods, and every
undefined value is ``None`` rather than a misleading zero.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import StrEnum

from .adaptive import AdaptiveSettings, TimingHistory, robust_threshold
from .analytics import Category, ResponseOutcome, SessionStatus
from .common import TIMED_PHASES, ReviewPhase
from .distraction import DistractionKind

MIN_RATE_SECONDS = 300.0
"""Rates (focus rate, distractions per hour) are shown from 5 minutes of eligible time."""
MIN_COMPARISON_SECONDS = 900.0
"""Both periods need 15 minutes of eligible time for a comparison."""
MIN_RESPONSE_SAMPLES = 5
"""Medians of response times are shown from this many samples."""
WEEKLY_AFTER_DAYS = 45
"""All time: the trend switches from days to weeks beyond this span."""


class Period(StrEnum):
    TODAY = "today"
    LAST_7_DAYS = "last_7_days"
    LAST_30_DAYS = "last_30_days"
    ALL_TIME = "all_time"

    @property
    def days(self) -> int | None:
        return {"today": 1, "last_7_days": 7, "last_30_days": 30}.get(self.value)


PERIOD_LABELS = {
    Period.TODAY: "Today",
    Period.LAST_7_DAYS: "Last 7 days",
    Period.LAST_30_DAYS: "Last 30 days",
    Period.ALL_TIME: "All time",
}
PREVIOUS_LABELS = {
    Period.TODAY: "yesterday",
    Period.LAST_7_DAYS: "the previous 7 days",
    Period.LAST_30_DAYS: "the previous 30 days",
}


@dataclass(frozen=True)
class DateRange:
    first: date | None
    """``None``: no lower bound (all time)."""
    last: date

    def contains(self, day: date) -> bool:
        return (self.first is None or self.first <= day) and day <= self.last


def period_range(period: Period, today: date) -> DateRange:
    days = period.days
    if days is None:
        return DateRange(None, today)
    return DateRange(today - timedelta(days=days - 1), today)


def previous_range(period: Period, today: date) -> DateRange | None:
    days = period.days
    if days is None:
        return None
    last = today - timedelta(days=days)
    return DateRange(last - timedelta(days=days - 1), last)


@dataclass(frozen=True)
class SessionRow:
    """One saved session record, as read back from storage."""

    local_date: date
    status: SessionStatus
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
    end_reason: str | None = None
    phone_monitored_seconds: float = 0.0
    phone_thresholds: int = 0
    phone_max_used_seconds: int = 0
    phone_nudges: int = 0


@dataclass(frozen=True)
class ResponseRow:
    local_date: date
    kind: DistractionKind
    outcome: ResponseOutcome
    was_away: bool
    resume_seconds: float | None
    return_seconds: float | None


@dataclass(frozen=True)
class Totals:
    sessions: int = 0
    incomplete_sessions: int = 0
    total_seconds: float = 0.0
    seconds: dict[Category, float] = field(default_factory=dict)
    distracted_by_kind: dict[DistractionKind, float] = field(default_factory=dict)
    longest_focus_seconds: float = 0.0
    review_attempts: int = 0
    incidents: int = 0
    episodes: dict[DistractionKind, int] = field(default_factory=dict)
    interventions: int = 0
    reminders: int = 0
    interventions_confirmed: int = 0
    phone_monitored_seconds: float = 0.0
    """Eligible time an Android phone confirmed monitoring (docs/ANALYTICS.md, Phone companion)."""
    phone_thresholds: int = 0
    phone_max_used_seconds: int = 0
    """The largest single-session iPhone threshold (never summed across sessions)."""
    phone_nudges: int = 0

    @property
    def has_phone_data(self) -> bool:
        return bool(
            self.phone_monitored_seconds
            or self.phone_thresholds
            or self.episodes.get(DistractionKind.PHONE)
            or self.distracted_by_kind.get(DistractionKind.PHONE)
        )

    def time(self, category: Category) -> float:
        return self.seconds.get(category, 0.0)

    @property
    def eligible_seconds(self) -> float:
        return self.time(Category.FOCUSED) + self.time(Category.DISTRACTED)

    @property
    def focus_rate(self) -> float | None:
        eligible = self.eligible_seconds
        return self.time(Category.FOCUSED) / eligible if eligible > 0 else None

    @property
    def distractions_per_hour(self) -> float | None:
        eligible = self.eligible_seconds
        return self.incidents / (eligible / 3600) if eligible > 0 else None

    @property
    def rates_reliable(self) -> bool:
        return self.eligible_seconds >= MIN_RATE_SECONDS


def totals(rows: Iterable[SessionRow], *, live_in_progress: bool = True) -> Totals:
    """Sum session rows. ``live_in_progress=False``: no session can be running (recording
    is off), so an ``in_progress`` row is really incomplete."""
    sessions = incomplete = attempts = incidents = interventions = reminders = confirmed = 0
    total = longest = monitored = 0.0
    thresholds = max_used = nudges = 0
    seconds: dict[Category, float] = {}
    by_kind: dict[DistractionKind, float] = {}
    episodes: dict[DistractionKind, int] = {}
    for row in rows:
        sessions += 1
        if row.status is SessionStatus.INCOMPLETE or (
            row.status is SessionStatus.IN_PROGRESS and not live_in_progress
        ):
            incomplete += 1
        total += row.total_seconds
        longest = max(longest, row.longest_focus_seconds)
        attempts += row.review_attempts
        incidents += row.incidents
        interventions += row.interventions
        reminders += row.reminders
        confirmed += row.interventions_confirmed
        monitored += row.phone_monitored_seconds
        thresholds += row.phone_thresholds
        max_used = max(max_used, row.phone_max_used_seconds)
        nudges += row.phone_nudges
        _add(seconds, row.seconds)
        _add(by_kind, row.distracted_by_kind)
        for kind, count in row.episodes.items():
            episodes[kind] = episodes.get(kind, 0) + count
    return Totals(
        sessions=sessions,
        incomplete_sessions=incomplete,
        total_seconds=total,
        seconds=seconds,
        distracted_by_kind=by_kind,
        longest_focus_seconds=longest,
        review_attempts=attempts,
        incidents=incidents,
        episodes=episodes,
        interventions=interventions,
        reminders=reminders,
        interventions_confirmed=confirmed,
        phone_monitored_seconds=monitored,
        phone_thresholds=thresholds,
        phone_max_used_seconds=max_used,
        phone_nudges=nudges,
    )


def _add[K](into: dict[K, float], values: dict[K, float]) -> None:
    for key, value in values.items():
        into[key] = into.get(key, 0.0) + value


@dataclass(frozen=True)
class Comparison:
    previous_label: str
    focus_rate_points: float
    """Focus-rate change in percentage points (current minus previous)."""
    per_hour_change: float
    """Change in distractions per eligible study hour."""


def compare(period: Period, current: Totals, previous: Totals | None) -> Comparison | None:
    if previous is None or period not in PREVIOUS_LABELS:
        return None
    if (
        current.eligible_seconds < MIN_COMPARISON_SECONDS
        or previous.eligible_seconds < MIN_COMPARISON_SECONDS
    ):
        return None
    now_rate, then_rate = current.focus_rate, previous.focus_rate
    now_hourly, then_hourly = current.distractions_per_hour, previous.distractions_per_hour
    assert now_rate is not None
    assert then_rate is not None
    assert now_hourly is not None
    assert then_hourly is not None
    return Comparison(
        PREVIOUS_LABELS[period],
        (now_rate - then_rate) * 100,
        now_hourly - then_hourly,
    )


@dataclass(frozen=True)
class ResponseSummary:
    samples: int = 0
    resumed: int = 0
    resume_median: float | None = None
    """``None`` below :data:`MIN_RESPONSE_SAMPLES`."""
    returned: int = 0
    return_median: float | None = None
    outcomes: dict[ResponseOutcome, int] = field(default_factory=dict)


def summarize_responses(rows: Iterable[ResponseRow]) -> ResponseSummary:
    rows = list(rows)
    resumes = [r.resume_seconds for r in rows if r.resume_seconds is not None]
    returns = [r.return_seconds for r in rows if r.was_away and r.return_seconds is not None]
    outcomes: dict[ResponseOutcome, int] = {}
    for row in rows:
        outcomes[row.outcome] = outcomes.get(row.outcome, 0) + 1
    return ResponseSummary(
        samples=len(rows),
        resumed=len(resumes),
        resume_median=_median(resumes),
        returned=len(returns),
        return_median=_median(returns),
        outcomes=outcomes,
    )


def _median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if len(values) >= MIN_RESPONSE_SAMPLES else None


@dataclass(frozen=True)
class TrendBucket:
    first: date
    last: date
    focused_seconds: float = 0.0
    distracted_seconds: float = 0.0
    incidents: int = 0

    @property
    def label(self) -> str:
        if self.first == self.last:
            return self.first.isoformat()
        return f"{self.first.isoformat()} to {self.last.isoformat()}"


def trend(rows: Sequence[SessionRow], span: DateRange) -> list[TrendBucket]:
    """Per day (or per week for a long all-time span), with empty buckets kept."""
    first = span.first
    if first is None:
        if not rows:
            return []
        first = min(r.local_date for r in rows)
    days = (span.last - first).days + 1
    weekly = span.first is None and days > WEEKLY_AFTER_DAYS
    if weekly:
        first -= timedelta(days=first.weekday())  # weeks start on Monday
    step = 7 if weekly else 1
    buckets: list[TrendBucket] = []
    start = first
    while start <= span.last:
        end = min(start + timedelta(days=step - 1), span.last)
        selected = [r for r in rows if start <= r.local_date <= end]
        buckets.append(
            TrendBucket(
                start,
                end,
                sum(r.seconds.get(Category.FOCUSED, 0.0) for r in selected),
                sum(r.seconds.get(Category.DISTRACTED, 0.0) for r in selected),
                sum(r.incidents for r in selected),
            )
        )
        start = end + timedelta(days=1)
    return buckets


@dataclass(frozen=True)
class Report:
    period: Period
    span: DateRange
    totals: Totals
    comparison: Comparison | None
    trend: tuple[TrendBucket, ...]
    responses: ResponseSummary

    @property
    def empty(self) -> bool:
        return self.totals.sessions == 0


def build_report(
    period: Period,
    today: date,
    sessions: Sequence[SessionRow],
    responses: Sequence[ResponseRow],
    *,
    live_in_progress: bool = True,
) -> Report:
    """``sessions``/``responses`` may cover more than the period (e.g. its predecessor)."""
    span = period_range(period, today)
    current = [r for r in sessions if span.contains(r.local_date)]
    previous_span = previous_range(period, today)
    previous = (
        totals(
            (r for r in sessions if previous_span.contains(r.local_date)),
            live_in_progress=live_in_progress,
        )
        if previous_span is not None
        else None
    )
    current_totals = totals(current, live_in_progress=live_in_progress)
    show_trend = period in (Period.LAST_7_DAYS, Period.LAST_30_DAYS, Period.ALL_TIME)
    return Report(
        period=period,
        span=span,
        totals=current_totals,
        comparison=compare(period, current_totals, previous),
        trend=tuple(trend(current, span)) if show_trend else (),
        responses=summarize_responses(r for r in responses if span.contains(r.local_date)),
    )


def query_range(period: Period, today: date) -> DateRange:
    """Dates to read from storage for a period's report (it and its predecessor)."""
    previous = previous_range(period, today)
    span = period_range(period, today)
    return DateRange(previous.first if previous is not None else span.first, span.last)


# -- Formatting (shared by the dashboard and tests) -------------------------------------------


def format_duration(seconds: float) -> str:
    """``45s``, ``2m 50s``, ``1h 05m``: seconds below an hour, so short periods can be
    told apart. Rounded to whole seconds first (so 59.6 s is ``1m 00s``)."""
    total = round(max(0.0, seconds))
    if total < 60:
        return f"{total}s"
    minutes, secs = divmod(total, 60)
    if minutes < 60:
        return f"{minutes}m {secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


def format_percent(rate: float | None) -> str:
    return "—" if rate is None else f"{rate * 100:.0f}%"


def format_number(value: float | None, decimals: int = 1) -> str:
    return "—" if value is None else f"{value:.{decimals}f}"


def format_change(value: float, unit: str = "", decimals: int = 1) -> str:
    """Signed change with an ASCII sign, e.g. ``+3 pts``, ``-0.6``, ``no change``."""
    rounded = round(value, decimals)
    if rounded == 0:
        return "no change"
    text = f"{rounded:+.{decimals}f}"
    return f"{text} {unit}".strip()


# -- Learned timings (shown in the report and the settings window) ---------------------------


@dataclass(frozen=True)
class PhaseLearning:
    phase: ReviewPhase
    samples: int
    needed: int
    """Timings needed before the threshold is learned."""
    window: int
    threshold_seconds: float
    learned: bool
    """The threshold comes from the learned timings (else it's the fixed one)."""


@dataclass(frozen=True)
class LearningSummary:
    adaptive_on: bool
    saved: bool
    """Learned timings are kept across restarts."""
    phases: tuple[PhaseLearning, ...]


def learning_summary(
    history: TimingHistory, *, adaptive_on: bool, fixed_threshold: float, saved: bool
) -> LearningSummary:
    """Where adaptive learning stands now, using the real threshold computation."""
    settings = AdaptiveSettings(enabled=adaptive_on)
    phases = []
    for phase in TIMED_PHASES:
        samples = history.count(phase)
        if adaptive_on and samples >= settings.min_observations:
            threshold = robust_threshold(history.samples(phase), settings)
            learned = True
        else:
            threshold, learned = fixed_threshold, False
        phases.append(
            PhaseLearning(
                phase, samples, settings.min_observations, history.window_size, threshold, learned
            )
        )
    return LearningSummary(adaptive_on, saved, tuple(phases))
