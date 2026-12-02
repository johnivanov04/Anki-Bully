"""Unit tests for the focus-loss detector and incident grouping."""

from __future__ import annotations

import pytest

from anki_bully.core.distraction import DistractionKind, IncidentTracker
from anki_bully.core.focus import FocusLossDetector

GRACE = 5.0


@pytest.fixture
def detector() -> FocusLossDetector:
    return FocusLossDetector(GRACE)


def test_grace_must_be_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        FocusLossDetector(0)


def test_not_away_by_default(detector: FocusLossDetector) -> None:
    assert not detector.is_away
    assert detector.check(100) is None
    assert detector.regained(100) is None


def test_grace_period_boundary(detector: FocusLossDetector) -> None:
    detector.lost(100)
    assert detector.check(100 + GRACE - 0.001) is None
    assert detector.check(100 + GRACE) == GRACE


def test_reported_once_per_absence(detector: FocusLossDetector) -> None:
    detector.lost(100)
    assert detector.check(106) == 6
    assert detector.check(200) is None
    assert detector.check(10_000) is None


def test_rearms_after_return(detector: FocusLossDetector) -> None:
    detector.lost(100)
    detector.check(110)
    assert detector.regained(120) == 20
    detector.lost(130)
    assert detector.check(134) is None
    assert detector.check(135) == 5


def test_repeated_loss_keeps_original_start(detector: FocusLossDetector) -> None:
    detector.lost(100)
    detector.lost(103)  # duplicate signal
    assert detector.away_since == 100
    assert detector.check(105) == 5


def test_brief_absences_never_reported(detector: FocusLossDetector) -> None:
    t = 100.0
    for _ in range(50):  # rapid flapping: 4 s away, 1 s back
        detector.lost(t)
        assert detector.check(t + 4) is None
        assert detector.regained(t + 4) == 4
        t += 5
    assert detector.check(t) is None


# -- Incidents -------------------------------------------------------------------------


def test_first_signal_opens_incident() -> None:
    incidents = IncidentTracker()
    assert not incidents.incident_open
    assert incidents.signal(DistractionKind.INACTIVITY) == (1, True)
    assert incidents.incident_open


def test_overlapping_signals_share_one_incident() -> None:
    incidents = IncidentTracker()
    incidents.signal(DistractionKind.FOCUS_LOSS)
    assert incidents.signal(DistractionKind.INACTIVITY) == (1, False)
    assert incidents.signal(DistractionKind.FOCUS_LOSS) == (1, False)
    assert incidents.incidents == 1
    assert incidents.signals(DistractionKind.FOCUS_LOSS) == 2
    assert incidents.signals(DistractionKind.INACTIVITY) == 1


def test_close_starts_next_incident() -> None:
    incidents = IncidentTracker()
    incidents.signal(DistractionKind.INACTIVITY)
    incidents.close()
    incidents.close()  # idempotent
    assert incidents.signal(DistractionKind.INACTIVITY) == (2, True)
    assert incidents.incidents == 2
