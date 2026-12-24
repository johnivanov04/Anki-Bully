"""Adaptive inactivity thresholds from robust statistics.

For each timed phase (question, answer) we keep a bounded rolling history of
*eligible* phase durations and derive a threshold::

    threshold = clamp(median + k * 1.4826 * MAD, min_threshold, max_threshold)

where MAD is the median absolute deviation. Until a phase has
``min_observations`` eligible samples, the configured fixed threshold is used
instead. The median and MAD tolerate up to ~50% outliers, unlike the mean and
standard deviation.

Which observations are eligible is decided by :meth:`AdaptiveThresholds.submit`:

- Invalid values (non-finite, <= 0, absurdly long) are rejected.
- Phases with positive evidence of non-study time are excluded: the user
  left Anki, or the phase was interrupted (an Anki dialog, a frozen UI, a
  card edit).
- Phases that only exceeded their inactivity threshold are ambiguous: the
  user may have been daydreaming or just working on a hard card. Excluding
  them would censor the distribution at the threshold, so the threshold
  could only ratchet down and could never learn slower study. Instead they
  are **recorded, capped** at ``slow_cap_factor`` x the phase's threshold.
  Genuinely slower study then pulls the median up, raising the threshold
  step by step (each step at most doubles the cap). A long in-app daydream
  only contributes a bounded value.

All parameters are provisional engineering defaults, not empirically
validated values.
"""

from __future__ import annotations

import math
import statistics
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from .common import TIMED_PHASES, ReviewPhase

SCALED_MAD_FACTOR = 1.4826
"""Makes MAD a consistent estimator of the standard deviation for normal data."""


@dataclass(frozen=True)
class AdaptiveSettings:
    enabled: bool = True
    window_size: int = 100
    min_observations: int = 20
    k: float = 3.0
    min_threshold_seconds: float = 25.0
    max_threshold_seconds: float = 180.0
    slow_cap_factor: float = 2.0
    """Threshold-exceeding phases with no other evidence: recorded, capped at this x threshold."""
    max_observation_seconds: float = 3600.0
    """Anything longer is treated as invalid timing data."""

    def __post_init__(self) -> None:
        if self.window_size < 1:
            raise ValueError("window_size must be at least 1")
        if not 1 <= self.min_observations <= self.window_size:
            raise ValueError("min_observations must be between 1 and window_size")
        if self.k < 0:
            raise ValueError("k must not be negative")
        if not 0 < self.min_threshold_seconds <= self.max_threshold_seconds:
            raise ValueError("need 0 < min_threshold_seconds <= max_threshold_seconds")
        if self.slow_cap_factor < 1:
            raise ValueError("slow_cap_factor must be at least 1")


class ThresholdSource(StrEnum):
    FIXED = "fixed"
    ADAPTIVE = "adaptive"
    COMPANION = "companion"
    """Decided by the paired phone (its grace period); the desktop only relays it."""


@dataclass(frozen=True)
class PhaseThreshold:
    seconds: float
    source: ThresholdSource
    observations: int = 0
    """Eligible observations behind an adaptive threshold (0 for fixed)."""


@dataclass(frozen=True)
class RobustStats:
    median: float
    mad: float

    @property
    def scaled_mad(self) -> float:
        return SCALED_MAD_FACTOR * self.mad


def robust_stats(samples: Sequence[float]) -> RobustStats:
    if not samples:
        raise ValueError("need at least one sample")
    median = statistics.median(samples)
    mad = statistics.median(abs(x - median) for x in samples)
    return RobustStats(median=median, mad=mad)


def robust_threshold(samples: Sequence[float], settings: AdaptiveSettings) -> float:
    """``median + k x scaled MAD``, clamped. A zero MAD simply yields the median."""
    stats = robust_stats(samples)
    raw = stats.median + settings.k * stats.scaled_mad
    return min(max(raw, settings.min_threshold_seconds), settings.max_threshold_seconds)


class TimingHistory:
    """Bounded rolling history of eligible durations, one window per timed phase.

    Lives in memory. The integration layer keeps one instance per Anki
    profile so it survives review sessions and config changes, and clears it
    when the profile closes. If the user opts in, the integration layer also
    saves it (:attr:`revision` says when it changed) and loads it back
    (:meth:`load`) when the profile opens again.
    """

    def __init__(self, window_size: int = AdaptiveSettings.window_size) -> None:
        self._window_size = window_size
        self._samples: dict[ReviewPhase, deque[float]] = {
            phase: deque(maxlen=window_size) for phase in TIMED_PHASES
        }
        self._revision = 0

    @property
    def revision(self) -> int:
        """Increases with every change, so callers can tell when to save."""
        return self._revision

    @property
    def window_size(self) -> int:
        return self._window_size

    def add(self, phase: ReviewPhase, seconds: float) -> None:
        self._window(phase).append(seconds)
        self._revision += 1

    def load(self, samples: dict[ReviewPhase, list[float]]) -> None:
        """Put saved samples (oldest first) *before* the ones already here.

        Samples already in memory are more recent, so they're kept last; the
        window keeps the most recent :attr:`window_size` per phase.
        """
        for phase in TIMED_PHASES:
            window = self._window(phase)
            merged = [*samples.get(phase, []), *window]
            window.clear()
            window.extend(merged)
        self._revision += 1

    def samples(self, phase: ReviewPhase) -> tuple[float, ...]:
        return tuple(self._window(phase))

    def count(self, phase: ReviewPhase) -> int:
        return len(self._window(phase))

    def clear(self) -> None:
        for window in self._samples.values():
            window.clear()
        self._revision += 1

    def resize(self, window_size: int) -> None:
        """Change the window, keeping the most recent samples."""
        if window_size == self._window_size:
            return
        self._window_size = window_size
        self._samples = {
            phase: deque(window, maxlen=window_size) for phase, window in self._samples.items()
        }

    def _window(self, phase: ReviewPhase) -> deque[float]:
        try:
            return self._samples[phase]
        except KeyError:
            raise ValueError(f"{phase} is not a timed phase") from None


class ObservationOutcome(StrEnum):
    RECORDED = "recorded"
    RECORDED_SLOW = "recorded_slow"
    """Exceeded its threshold with no other evidence of distraction; recorded, capped."""
    EXCLUDED_BREAK = "excluded_break"
    """Overlapped an intentional break."""
    EXCLUDED_FOCUS_LOSS = "excluded_focus_loss"
    EXCLUDED_INTERRUPTED = "excluded_interrupted"
    EXCLUDED_INVALID = "excluded_invalid"

    @property
    def recorded(self) -> bool:
        return self in (ObservationOutcome.RECORDED, ObservationOutcome.RECORDED_SLOW)


@dataclass(frozen=True)
class PhaseObservation:
    """One finished question or answer phase, as measured by the session tracker."""

    phase: ReviewPhase
    seconds: float
    """Active duration: wall time minus legitimate pauses such as audio playback."""
    threshold: PhaseThreshold
    """The threshold that was locked in when the phase began."""
    focus_lost: bool = False
    interrupted: bool = False
    inactivity_detected: bool = False
    on_break: bool = False
    """The phase overlapped an intentional break (any part of it)."""


@dataclass(frozen=True)
class ObservationResult:
    phase: ReviewPhase
    seconds: float
    outcome: ObservationOutcome
    recorded_seconds: float | None
    """Value added to the history (possibly capped), or ``None`` if excluded."""


class AdaptiveThresholds:
    """Chooses per-phase thresholds and curates the history they are learned from."""

    def __init__(self, history: TimingHistory, settings: AdaptiveSettings | None = None) -> None:
        self.settings = settings or AdaptiveSettings()
        self.history = history
        history.resize(self.settings.window_size)

    def threshold_for(self, phase: ReviewPhase, fallback_seconds: float) -> PhaseThreshold:
        """Threshold for a phase starting now. Fixed until enough observations exist."""
        if not self.settings.enabled or phase not in TIMED_PHASES:
            return PhaseThreshold(fallback_seconds, ThresholdSource.FIXED)
        samples = self.history.samples(phase)
        if len(samples) < self.settings.min_observations:
            return PhaseThreshold(fallback_seconds, ThresholdSource.FIXED)
        return PhaseThreshold(
            robust_threshold(samples, self.settings), ThresholdSource.ADAPTIVE, len(samples)
        )

    def submit(self, observation: PhaseObservation) -> ObservationResult:
        """Classify an observation and record it if eligible.

        Observations are collected even when adaptive detection is disabled,
        so switching it on later doesn't start from zero.
        """
        outcome, value = self._classify(observation)
        if value is not None:
            self.history.add(observation.phase, value)
        return ObservationResult(observation.phase, observation.seconds, outcome, value)

    def _classify(self, obs: PhaseObservation) -> tuple[ObservationOutcome, float | None]:
        seconds = obs.seconds
        if obs.on_break:
            return ObservationOutcome.EXCLUDED_BREAK, None
        if (
            obs.phase not in TIMED_PHASES
            or not math.isfinite(seconds)
            or seconds <= 0
            or seconds > self.settings.max_observation_seconds
        ):
            return ObservationOutcome.EXCLUDED_INVALID, None
        if obs.interrupted:
            return ObservationOutcome.EXCLUDED_INTERRUPTED, None
        if obs.focus_lost:
            return ObservationOutcome.EXCLUDED_FOCUS_LOSS, None
        if obs.inactivity_detected or seconds >= obs.threshold.seconds:
            cap = self.settings.slow_cap_factor * obs.threshold.seconds
            return ObservationOutcome.RECORDED_SLOW, min(seconds, cap)
        return ObservationOutcome.RECORDED, seconds
