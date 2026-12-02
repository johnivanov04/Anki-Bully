"""Tests for the robust-statistics threshold engine."""

from __future__ import annotations

import math

import pytest

from anki_bully.core.adaptive import (
    SCALED_MAD_FACTOR,
    AdaptiveSettings,
    AdaptiveThresholds,
    ObservationOutcome,
    PhaseObservation,
    PhaseThreshold,
    ThresholdSource,
    TimingHistory,
    robust_stats,
    robust_threshold,
)
from anki_bully.core.common import ReviewPhase

Q, A = ReviewPhase.QUESTION, ReviewPhase.ANSWER
DEFAULTS = AdaptiveSettings()
FIXED_60 = PhaseThreshold(60.0, ThresholdSource.FIXED)


def model(
    samples: dict[ReviewPhase, list[float]] | None = None, **settings: object
) -> AdaptiveThresholds:
    history = TimingHistory()
    for phase, values in (samples or {}).items():
        for value in values:
            history.add(phase, value)
    return AdaptiveThresholds(history, AdaptiveSettings(**settings))  # type: ignore[arg-type]


def observe(
    seconds: float, threshold: PhaseThreshold = FIXED_60, **flags: bool
) -> PhaseObservation:
    return PhaseObservation(phase=Q, seconds=seconds, threshold=threshold, **flags)


# -- Defaults -----------------------------------------------------------------------


def test_provisional_defaults() -> None:
    assert (
        AdaptiveSettings(
            enabled=True,
            window_size=100,
            min_observations=20,
            k=3.0,
            min_threshold_seconds=25.0,
            max_threshold_seconds=180.0,
            slow_cap_factor=2.0,
            max_observation_seconds=3600.0,
        )
        == DEFAULTS
    )
    assert SCALED_MAD_FACTOR == 1.4826


@pytest.mark.parametrize(
    "bad",
    [
        {"window_size": 0},
        {"min_observations": 0},
        {"min_observations": 101},
        {"k": -1},
        {"min_threshold_seconds": 0},
        {"min_threshold_seconds": 200, "max_threshold_seconds": 100},
        {"slow_cap_factor": 0.5},
    ],
)
def test_invalid_settings_rejected(bad: dict[str, float]) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 (several messages)
        AdaptiveSettings(**bad)  # type: ignore[arg-type]


# -- Exact statistics -----------------------------------------------------------------


def test_robust_stats_odd_count() -> None:
    # median 3; |x - 3| = [2, 1, 0, 1, 97] -> MAD = 1
    stats = robust_stats([1, 2, 3, 4, 100])
    assert stats.median == 3
    assert stats.mad == 1
    assert stats.scaled_mad == pytest.approx(1.4826)


def test_robust_stats_even_count() -> None:
    # median 2.5; |x - 2.5| = [1.5, 0.5, 0.5, 1.5] -> MAD = 1.0
    stats = robust_stats([4, 1, 3, 2])
    assert stats.median == 2.5
    assert stats.mad == 1.0


def test_robust_stats_requires_samples() -> None:
    with pytest.raises(ValueError, match="at least one"):
        robust_stats([])


def test_robust_threshold_exact_unclamped() -> None:
    # median 40; deviations [5, 0, 5] -> MAD 5; 40 + 3 * 1.4826 * 5 = 62.239
    assert robust_threshold([35, 40, 45], DEFAULTS) == pytest.approx(40 + 3 * 1.4826 * 5)
    assert robust_threshold([35, 40, 45], DEFAULTS) == pytest.approx(62.239)


def test_k_scales_variability() -> None:
    settings = AdaptiveSettings(k=1.0)
    assert robust_threshold([35, 40, 45], settings) == pytest.approx(40 + 1.4826 * 5)


def test_zero_mad_uses_median() -> None:
    assert robust_threshold([50.0] * 30, DEFAULTS) == 50.0


def test_zero_mad_below_minimum_is_clamped() -> None:
    assert robust_threshold([10.0] * 30, DEFAULTS) == 25.0


def test_clamped_to_maximum() -> None:
    # median 170, MAD 20 -> 170 + 88.956 = 258.956 -> 180
    assert robust_threshold([150, 170, 190], DEFAULTS) == 180.0


def test_extreme_outliers_barely_move_threshold() -> None:
    clean = [8.0, 9.0, 10.0, 11.0, 12.0] * 6
    with_outliers = [*clean, 3000.0, 3000.0, 2500.0, 900.0]
    # Median and MAD shift by at most one rank step; a mean/SD rule would explode.
    assert robust_threshold(clean, AdaptiveSettings(min_threshold_seconds=1)) == pytest.approx(
        10 + 3 * 1.4826 * 1
    )
    assert robust_threshold(
        with_outliers, AdaptiveSettings(min_threshold_seconds=1)
    ) == pytest.approx(10 + 3 * 1.4826 * 1)


# -- Rolling history -----------------------------------------------------------------


def test_history_keeps_phases_separate() -> None:
    history = TimingHistory()
    history.add(Q, 5)
    history.add(A, 2)
    history.add(A, 3)
    assert history.samples(Q) == (5,)
    assert history.samples(A) == (2, 3)


def test_history_evicts_oldest_beyond_window() -> None:
    history = TimingHistory(window_size=100)
    for i in range(150):
        history.add(Q, float(i))
    assert history.count(Q) == 100
    assert history.samples(Q)[0] == 50.0
    assert history.samples(Q)[-1] == 149.0


def test_history_resize_keeps_most_recent() -> None:
    history = TimingHistory(window_size=10)
    for i in range(10):
        history.add(Q, float(i))
    history.resize(3)
    assert history.samples(Q) == (7.0, 8.0, 9.0)
    history.add(Q, 10.0)
    assert history.samples(Q) == (8.0, 9.0, 10.0)


def test_history_clear() -> None:
    history = TimingHistory()
    history.add(Q, 1)
    history.add(A, 1)
    history.clear()
    assert history.count(Q) == history.count(A) == 0


def test_history_rejects_untimed_phase() -> None:
    with pytest.raises(ValueError, match="not a timed phase"):
        TimingHistory().add(ReviewPhase.WAITING, 1)


def test_model_applies_window_size_to_shared_history() -> None:
    history = TimingHistory(window_size=100)
    AdaptiveThresholds(history, AdaptiveSettings(window_size=30, min_observations=10))
    assert history.window_size == 30


# -- Threshold selection ----------------------------------------------------------------


def test_cold_start_uses_fixed_until_minimum_observations() -> None:
    m = model({Q: [10.0] * 19})
    assert m.threshold_for(Q, 60) == PhaseThreshold(60, ThresholdSource.FIXED)
    m.history.add(Q, 10.0)
    assert m.threshold_for(Q, 60) == PhaseThreshold(25.0, ThresholdSource.ADAPTIVE, 20)


def test_question_and_answer_distributions_are_independent() -> None:
    m = model({Q: [40.0] * 25, A: [3.0] * 5})
    assert m.threshold_for(Q, 60) == PhaseThreshold(40.0, ThresholdSource.ADAPTIVE, 25)
    assert m.threshold_for(A, 60) == PhaseThreshold(60, ThresholdSource.FIXED)
    m.history.samples(A)  # untouched by question data
    assert m.history.count(A) == 5


def test_waiting_phase_always_fixed() -> None:
    m = model({Q: [40.0] * 25, A: [40.0] * 25})
    assert m.threshold_for(ReviewPhase.WAITING, 60).source is ThresholdSource.FIXED


def test_disabled_adaptive_uses_fixed_but_still_learns() -> None:
    m = model({Q: [40.0] * 25}, enabled=False)
    assert m.threshold_for(Q, 60) == PhaseThreshold(60, ThresholdSource.FIXED)
    assert m.submit(observe(12)).outcome is ObservationOutcome.RECORDED
    assert m.history.count(Q) == 26


# -- Observation classification ----------------------------------------------------------


def test_clean_observation_recorded() -> None:
    m = model()
    result = m.submit(observe(12.5))
    assert result.outcome is ObservationOutcome.RECORDED
    assert result.recorded_seconds == 12.5
    assert m.history.samples(Q) == (12.5,)


@pytest.mark.parametrize("bad", [math.nan, math.inf, -math.inf, -1.0, 0.0, 3600.001])
def test_invalid_timing_rejected(bad: float) -> None:
    m = model()
    result = m.submit(observe(bad))
    assert result.outcome is ObservationOutcome.EXCLUDED_INVALID
    assert result.recorded_seconds is None
    assert m.history.count(Q) == 0


def test_untimed_phase_rejected() -> None:
    m = model()
    obs = PhaseObservation(phase=ReviewPhase.WAITING, seconds=5, threshold=FIXED_60)
    assert m.submit(obs).outcome is ObservationOutcome.EXCLUDED_INVALID


def test_interrupted_observation_excluded() -> None:
    m = model()
    assert m.submit(observe(10, interrupted=True)).outcome is (
        ObservationOutcome.EXCLUDED_INTERRUPTED
    )
    assert m.history.count(Q) == 0


def test_focus_loss_observation_excluded() -> None:
    m = model()
    assert m.submit(observe(10, focus_lost=True)).outcome is ObservationOutcome.EXCLUDED_FOCUS_LOSS
    assert m.history.count(Q) == 0


def test_interruption_takes_precedence_over_focus_loss() -> None:
    result = model().submit(observe(10, interrupted=True, focus_lost=True))
    assert result.outcome is ObservationOutcome.EXCLUDED_INTERRUPTED


def test_inactivity_only_observation_recorded_uncapped_within_cap() -> None:
    m = model()
    result = m.submit(observe(90, inactivity_detected=True))  # threshold 60, cap 120
    assert result.outcome is ObservationOutcome.RECORDED_SLOW
    assert result.recorded_seconds == 90


def test_inactivity_only_observation_capped() -> None:
    m = model()
    result = m.submit(observe(900, inactivity_detected=True))  # a long in-app daydream
    assert result.outcome is ObservationOutcome.RECORDED_SLOW
    assert result.recorded_seconds == 120  # 2 x 60
    assert m.history.samples(Q) == (120,)


def test_exceeding_threshold_between_ticks_counts_as_slow() -> None:
    result = model().submit(observe(60.4))  # ended before the next 1 s poll
    assert result.outcome is ObservationOutcome.RECORDED_SLOW
    assert result.recorded_seconds == 60.4


# -- Behavior over time -------------------------------------------------------------------


def run_phases(
    m: AdaptiveThresholds, durations: float | list[float], count: int
) -> list[ObservationOutcome]:
    """Simulate ``count`` question phases cycling through ``durations``.

    The threshold is locked at the start of each phase, as the tracker does.
    """
    cycle = durations if isinstance(durations, list) else [durations]
    outcomes = []
    for i in range(count):
        seconds = cycle[i % len(cycle)]
        threshold = m.threshold_for(Q, 60)
        outcomes.append(
            m.submit(
                PhaseObservation(
                    phase=Q,
                    seconds=seconds,
                    threshold=threshold,
                    inactivity_detected=seconds >= threshold.seconds,
                )
            ).outcome
        )
    return outcomes


def test_adapts_to_legitimately_slower_study() -> None:
    m = model()
    run_phases(m, 10, 100)
    assert m.threshold_for(Q, 60).seconds == 25  # fast reviewer: clamped minimum

    # Harder material: cards now take 60-80 s, up to 3x the current threshold.
    outcomes = run_phases(m, [60.0, 65.0, 70.0, 75.0, 80.0], 150)
    final = m.threshold_for(Q, 60)
    assert final.source is ThresholdSource.ADAPTIVE
    assert final.seconds == pytest.approx(70 + 3 * 1.4826 * 5)  # median 70, MAD 5
    # Early phases were flagged and capped; once adapted they're ordinary again.
    assert outcomes[0] is ObservationOutcome.RECORDED_SLOW
    assert outcomes[-1] is ObservationOutcome.RECORDED


def test_returns_to_faster_study_as_window_rolls() -> None:
    m = model({Q: [70.0] * 100})
    assert m.threshold_for(Q, 60).seconds == 70
    run_phases(m, 10, 100)
    assert m.threshold_for(Q, 60).seconds == 25


def test_distracted_phases_do_not_inflate_threshold() -> None:
    m = model({Q: [10.0] * 50})
    for _ in range(50):
        m.submit(observe(600, threshold=m.threshold_for(Q, 60), focus_lost=True))
    assert m.threshold_for(Q, 60).seconds == 25
    assert m.history.count(Q) == 50


def test_occasional_in_app_daydreams_have_bounded_effect() -> None:
    m = model({Q: [10.0, 11.0, 12.0, 13.0, 14.0] * 18})  # 90 samples, median 12
    before = m.threshold_for(Q, 60).seconds
    run_phases(m, 900, 10)  # ten 15-minute stares at one card: 10% of the window
    after = m.threshold_for(Q, 60).seconds
    assert before == 25
    assert after <= 30  # each recorded as 2 x 25 = 50 s, not 900 s
