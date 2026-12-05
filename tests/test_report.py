"""Report aggregation: periods, totals, rates, comparisons, trends and formatting."""

from __future__ import annotations

import re
from datetime import date, timedelta
from pathlib import Path

import pytest

from anki_bully.core.adaptive import TimingHistory
from anki_bully.core.analytics import Category, ResponseOutcome, SessionStatus
from anki_bully.core.common import ReviewPhase
from anki_bully.core.distraction import DistractionKind
from anki_bully.core.report import (
    MIN_COMPARISON_SECONDS,
    MIN_RATE_SECONDS,
    MIN_RESPONSE_SAMPLES,
    DateRange,
    Period,
    ResponseRow,
    SessionRow,
    build_report,
    compare,
    format_change,
    format_duration,
    format_number,
    format_percent,
    learning_summary,
    period_range,
    previous_range,
    query_range,
    summarize_responses,
    totals,
    trend,
)

TODAY = date(2026, 3, 10)
FL, IA = DistractionKind.FOCUS_LOSS, DistractionKind.INACTIVITY


def row(
    day: date = TODAY,
    *,
    focused: float = 900.0,
    distracted: float = 100.0,
    breaks: float = 0.0,
    excluded: float = 0.0,
    unobservable: float = 0.0,
    incidents: int = 2,
    attempts: int = 50,
    status: SessionStatus = SessionStatus.COMPLETE,
    longest: float = 300.0,
) -> SessionRow:
    return SessionRow(
        local_date=day,
        status=status,
        total_seconds=focused + distracted + breaks + excluded + unobservable,
        seconds={
            Category.FOCUSED: focused,
            Category.DISTRACTED: distracted,
            Category.BREAK: breaks,
            Category.EXCLUDED: excluded,
            Category.UNOBSERVABLE: unobservable,
        },
        distracted_by_kind={FL: distracted * 0.75, IA: distracted * 0.25},
        longest_focus_seconds=longest,
        review_attempts=attempts,
        incidents=incidents,
        episodes={FL: incidents, IA: 1},
        interventions=3,
        reminders=1,
        interventions_confirmed=2,
    )


# -- Periods ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("period", "first", "previous"),
    [
        (Period.TODAY, TODAY, DateRange(date(2026, 3, 9), date(2026, 3, 9))),
        (Period.LAST_7_DAYS, date(2026, 3, 4), DateRange(date(2026, 2, 25), date(2026, 3, 3))),
        (Period.LAST_30_DAYS, date(2026, 2, 9), DateRange(date(2026, 1, 10), date(2026, 2, 8))),
        (Period.ALL_TIME, None, None),
    ],
)
def test_period_ranges(period: Period, first: date | None, previous: DateRange | None) -> None:
    assert period_range(period, TODAY) == DateRange(first, TODAY)
    assert previous_range(period, TODAY) == previous
    query = query_range(period, TODAY)
    assert query.last == TODAY
    assert query.first == (previous.first if previous else None)


def test_periods_filter_sessions_by_their_start_date() -> None:
    rows = [row(TODAY - timedelta(days=n)) for n in range(40)]
    assert build_report(Period.TODAY, TODAY, rows, []).totals.sessions == 1
    assert build_report(Period.LAST_7_DAYS, TODAY, rows, []).totals.sessions == 7
    assert build_report(Period.LAST_30_DAYS, TODAY, rows, []).totals.sessions == 30
    assert build_report(Period.ALL_TIME, TODAY, rows, []).totals.sessions == 40


def test_sessions_after_today_are_left_out() -> None:
    """A wall clock that was ahead when a session started can't leak into today."""
    report = build_report(Period.ALL_TIME, TODAY, [row(TODAY + timedelta(days=1))], [])
    assert report.empty


# -- Totals and rates ------------------------------------------------------------------------


def test_totals_sum_and_rates_use_summed_numerators_and_denominators() -> None:
    a = row(focused=900, distracted=100, incidents=2, breaks=60, excluded=30, unobservable=10)
    b = row(focused=2700, distracted=900, incidents=10, longest=1200)
    t = totals([a, b])
    assert t.sessions == 2
    assert t.eligible_seconds == 4600
    assert t.total_seconds == 4700
    assert t.focus_rate == pytest.approx(3600 / 4600)
    assert t.focus_rate != pytest.approx((0.9 + 0.75) / 2), "not an average of session rates"
    assert t.distractions_per_hour == pytest.approx(12 / (4600 / 3600))
    assert t.longest_focus_seconds == 1200
    assert t.review_attempts == 100
    assert t.episodes == {FL: 12, IA: 2}
    assert t.distracted_by_kind == {FL: 750.0, IA: 250.0}
    assert t.interventions == 6
    assert t.interventions_confirmed == 4


def test_zero_denominators_give_undefined_rates() -> None:
    t = totals([row(focused=0, distracted=0, breaks=600, incidents=0)])
    assert t.eligible_seconds == 0
    assert t.focus_rate is None
    assert t.distractions_per_hour is None
    assert not t.rates_reliable
    assert totals([]).focus_rate is None


def test_rates_need_enough_study_time_to_be_shown() -> None:
    assert not totals([row(focused=MIN_RATE_SECONDS - 101, distracted=100)]).rates_reliable
    assert totals([row(focused=MIN_RATE_SECONDS - 100, distracted=100)]).rates_reliable


def test_incomplete_sessions_are_counted() -> None:
    rows = [row(status=SessionStatus.INCOMPLETE), row(status=SessionStatus.IN_PROGRESS), row()]
    assert totals(rows).incomplete_sessions == 1, "in progress is live while recording"
    assert totals(rows, live_in_progress=False).incomplete_sessions == 2


# -- Comparisons ---------------------------------------------------------------------------------


def test_comparison_covers_rates_only_and_needs_enough_time_in_both_periods() -> None:
    current = totals([row(focused=1800, distracted=200, incidents=2)])
    previous = totals([row(focused=1600, distracted=400, incidents=6)])
    comparison = compare(Period.LAST_7_DAYS, current, previous)
    assert comparison is not None
    assert comparison.previous_label == "the previous 7 days"
    assert comparison.focus_rate_points == pytest.approx(10.0)
    assert comparison.per_hour_change == pytest.approx(3.6 - 10.8)
    short = totals([row(focused=MIN_COMPARISON_SECONDS - 101, distracted=100)])
    assert compare(Period.LAST_7_DAYS, current, short) is None
    assert compare(Period.LAST_7_DAYS, short, previous) is None
    assert compare(Period.ALL_TIME, current, previous) is None
    assert compare(Period.TODAY, current, None) is None


def test_today_is_compared_with_yesterday() -> None:
    rows = [row(TODAY), row(TODAY - timedelta(days=1), focused=500, distracted=500)]
    report = build_report(Period.TODAY, TODAY, rows, [])
    assert report.comparison is not None
    assert report.comparison.previous_label == "yesterday"
    assert report.totals.sessions == 1, "yesterday is only the comparison"


# -- Trend ----------------------------------------------------------------------------------------


def test_trend_has_a_bucket_for_every_day_including_empty_ones() -> None:
    rows = [row(TODAY, focused=100, distracted=10, incidents=1), row(TODAY, focused=50)]
    rows.append(row(TODAY - timedelta(days=3), focused=70, distracted=5, incidents=3))
    buckets = trend(rows, period_range(Period.LAST_7_DAYS, TODAY))
    assert [b.first for b in buckets] == [TODAY - timedelta(days=n) for n in range(6, -1, -1)]
    assert buckets[-1].focused_seconds == 150
    assert buckets[-1].distracted_seconds == 110
    assert buckets[-1].incidents == 3
    assert buckets[3].focused_seconds == 70
    assert sum(b.focused_seconds for b in buckets) == 220


def test_all_time_trend_switches_to_weeks_for_long_spans() -> None:
    old = TODAY - timedelta(days=100)
    rows = [row(old), row(TODAY)]
    span = period_range(Period.ALL_TIME, TODAY)
    weekly = trend(rows, span)
    assert all(b.first.weekday() == 0 for b in weekly), "weeks start on Monday"
    assert weekly[0].first <= old <= weekly[0].last
    assert weekly[-1].last == TODAY
    assert sum(b.focused_seconds for b in weekly) == 1800
    short = trend([row(TODAY - timedelta(days=10)), row(TODAY)], span)
    assert len(short) == 11, "daily for short spans"
    assert trend([], span) == []


def test_today_has_no_trend() -> None:
    assert build_report(Period.TODAY, TODAY, [row()], []).trend == ()


# -- Responses ------------------------------------------------------------------------------------


def response(
    outcome: ResponseOutcome = ResponseOutcome.RESUMED,
    resume: float | None = 10.0,
    returned: float | None = None,
    *,
    away: bool = False,
    day: date = TODAY,
) -> ResponseRow:
    return ResponseRow(day, FL, outcome, away, resume, returned)


def test_response_medians_need_enough_samples() -> None:
    few = [response(resume=float(n)) for n in range(MIN_RESPONSE_SAMPLES - 1)]
    summary = summarize_responses(few)
    assert summary.resumed == MIN_RESPONSE_SAMPLES - 1
    assert summary.resume_median is None
    enough = [response(resume=float(n)) for n in (5, 1, 9, 3, 7)]
    assert summarize_responses(enough).resume_median == 5


def test_return_times_only_count_messages_delivered_while_away() -> None:
    rows = [response(returned=float(n), away=True) for n in (10, 20, 30, 40, 50)]
    rows.append(response(returned=999.0, away=False))
    rows.append(response(ResponseOutcome.SESSION_ENDED, None, 5.0, away=True))
    rows.append(response(ResponseOutcome.SUPERSEDED, None))
    summary = summarize_responses(rows)
    assert summary.returned == 6
    assert summary.return_median == 25, "median of 5, 10, 20, 30, 40, 50"
    assert summary.resumed == 6
    assert summary.samples == 8
    assert summary.outcomes == {
        ResponseOutcome.RESUMED: 6,
        ResponseOutcome.SESSION_ENDED: 1,
        ResponseOutcome.SUPERSEDED: 1,
    }


def test_report_responses_are_filtered_to_the_period() -> None:
    rows = [response(day=TODAY), response(day=TODAY - timedelta(days=8))]
    report = build_report(Period.LAST_7_DAYS, TODAY, [row()], rows)
    assert report.responses.samples == 1


# -- Learned timings ------------------------------------------------------------------------------


def test_learning_summary_uses_the_real_threshold_computation() -> None:
    history = TimingHistory()
    for value in range(1, 31):
        history.add(ReviewPhase.QUESTION, 40.0 + value % 3)
    for _ in range(5):
        history.add(ReviewPhase.ANSWER, 5.0)
    summary = learning_summary(history, adaptive_on=True, fixed_threshold=60.0, saved=True)
    question, answer = summary.phases
    assert question.learned
    assert question.samples == 30
    assert 41 <= question.threshold_seconds <= 50
    assert not answer.learned
    assert (answer.samples, answer.needed, answer.threshold_seconds) == (5, 20, 60.0)
    assert summary.saved
    off = learning_summary(history, adaptive_on=False, fixed_threshold=60.0, saved=False)
    assert not any(p.learned for p in off.phases)


# -- Formatting -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (0, "0s"),
        (44.6, "45s"),
        (59.6, "1m 00s"),
        (60, "1m 00s"),
        (170, "2m 50s"),
        (200, "3m 20s"),
        (3599, "59m 59s"),
        (3599.6, "1h 00m"),
        (3600, "1h 00m"),
        (5430, "1h 30m"),
    ],
)
def test_format_duration(seconds: float, text: str) -> None:
    assert format_duration(seconds) == text
    assert format_duration(-5) == "0s"


def test_short_durations_that_differ_by_seconds_look_different() -> None:
    assert format_duration(170) != format_duration(200)
    assert format_duration(170.5) == "2m 50s", "the session in the user's export"


def test_format_values_and_changes() -> None:
    assert format_percent(None) == "—"
    assert format_percent(0.856) == "86%"
    assert format_number(None) == "—"
    assert format_number(4.44) == "4.4"
    assert format_change(3.04, "pts", 0) == "+3 pts"
    assert format_change(-0.61) == "-0.6"
    assert format_change(0.04) == "no change"


# -- Theme safety of the Phase 5 UI (static; runs without Qt) -----------------------------------

UI_SOURCES = [
    Path(__file__).resolve().parents[1] / "anki_bully" / "integration" / name
    for name in ("report_window.py", "layout.py", "data_actions.py")
]


@pytest.mark.parametrize("path", UI_SOURCES, ids=lambda p: p.name)
def test_ui_sets_no_colors_or_styles(path: Path) -> None:
    """Colors come only from the palette's roles, so Anki's light and dark themes apply."""
    source = path.read_text(encoding="utf-8")
    for pattern in (
        r"setStyleSheet",
        r"setPalette",
        r"QColor\(",
        r"#[0-9a-fA-F]{3,6}\b",
        r"color\s*:",
        r"Qt\.GlobalColor",
    ):
        assert not re.search(pattern, source), pattern
