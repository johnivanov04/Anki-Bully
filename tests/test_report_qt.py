"""The real Qt Focus Report, driven offscreen with synthetic data.

Needs Anki's ``aqt`` and PyQt6; skipped otherwise. The static theme check for
the report's source lives in ``test_report.py`` so it always runs.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest

from anki_bully.core.adaptive import TimingHistory
from anki_bully.core.analytics import Category, ResponseOutcome, SessionStatus
from anki_bully.core.common import ReviewPhase
from anki_bully.core.distraction import DistractionKind
from anki_bully.core.report import (
    Period,
    ResponseRow,
    SessionRow,
    build_report,
    learning_summary,
)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
qt = pytest.importorskip("aqt.qt", reason="needs Anki's aqt and PyQt6")
from anki_bully.integration import data_actions, report_window  # noqa: E402
from anki_bully.integration.addon import DataHooks, ReportHooks  # noqa: E402
from anki_bully.integration.analytics import DataStatus, ReportResult  # noqa: E402
from anki_bully.integration.report_window import ReportWindow, tile_values  # noqa: E402
from tests import qt_layout  # noqa: E402

TODAY = date(2026, 3, 10)
FL, IA = DistractionKind.FOCUS_LOSS, DistractionKind.INACTIVITY


@pytest.fixture(scope="module")
def app() -> Any:
    return qt.QApplication.instance() or qt.QApplication([])


def row(day: date, focused: float = 1800.0, distracted: float = 200.0) -> SessionRow:
    return SessionRow(
        local_date=day,
        status=SessionStatus.COMPLETE,
        total_seconds=focused + distracted + 60,
        seconds={
            Category.FOCUSED: focused,
            Category.DISTRACTED: distracted,
            Category.BREAK: 60.0,
            Category.EXCLUDED: 0.0,
            Category.UNOBSERVABLE: 0.0,
        },
        distracted_by_kind={FL: distracted * 0.75, IA: distracted * 0.25},
        longest_focus_seconds=900.0,
        review_attempts=120,
        incidents=4,
        episodes={FL: 3, IA: 2},
        interventions=5,
        reminders=1,
        interventions_confirmed=4,
    )


class Source:
    """What the add-on would provide, recorded for assertions."""

    def __init__(self) -> None:
        self.rows: list[SessionRow] = [row(TODAY - timedelta(days=n)) for n in (0, 1, 3, 9)]
        self.responses = [
            ResponseRow(TODAY, FL, ResponseOutcome.RESUMED, True, float(n), float(n) / 2)
            for n in (10, 20, 30, 40, 50)
        ]
        self.collecting = True
        self.stored = True
        self.problem: str | None = None
        self.broken = False
        self.periods: list[Period] = []
        self.closed = 0
        self.settings_opened = 0
        self.exported: list[Path] = []
        self.history = TimingHistory()

    def load(self, period: Period) -> ReportResult:
        self.periods.append(period)
        if self.broken:
            return ReportResult(None, "Your focus data couldn't be read. See the add-on log.")
        return ReportResult(build_report(period, TODAY, self.rows, self.responses), self.problem)

    def export(self, path: Path) -> int:
        self.exported.append(path)
        return len(self.rows)

    def hooks(self) -> ReportHooks:
        data = DataHooks(
            status=lambda: DataStatus(self.collecting, False, Path("/d"), self.stored, False),
            learning=lambda: learning_summary(
                self.history, adaptive_on=True, fixed_threshold=60.0, saved=False
            ),
            open_report=lambda: None,
            export_csv=self.export,
            delete_analytics=lambda: True,
            reset_timings=lambda: True,
        )
        return ReportHooks(
            load_report=self.load,
            data=data,
            open_settings=self._open_settings,
            on_closed=self._closed,
            logger=logging.getLogger("test.report"),
        )

    def _open_settings(self) -> None:
        self.settings_opened += 1

    def _closed(self) -> None:
        self.closed += 1


@pytest.fixture
def source() -> Source:
    return Source()


@pytest.fixture
def window(app: Any, source: Source) -> Iterator[ReportWindow]:
    win = ReportWindow(None, source.hooks())
    win.show()
    app.processEvents()
    yield win
    win.close()


def visible(widget: Any) -> bool:
    return not widget.isHidden()


# -- Periods and metrics ------------------------------------------------------------------------


def test_opens_on_the_last_7_days_and_switches_periods(
    window: ReportWindow, source: Source
) -> None:
    assert window.period is Period.LAST_7_DAYS
    assert source.periods == [Period.LAST_7_DAYS]
    tabs = [window._tabs.tabText(i) for i in range(window._tabs.count())]
    assert tabs == ["&Today", "Last &7 days", "Last &30 days", "A&ll time"]
    window.set_period(Period.ALL_TIME)
    assert source.periods[-1] is Period.ALL_TIME
    assert window.report is not None
    assert window.report.totals.sessions == 4
    window.set_period(Period.TODAY)
    assert window.report is not None
    assert window.report.totals.sessions == 1


def test_tiles_show_the_report_values(window: ReportWindow) -> None:
    report = window.report
    assert report is not None
    expected = tile_values(report)
    shown = [(t.caption.text(), t.value.text()) for t in window._tiles]
    assert shown == [(v.caption, v.value) for v in expected]
    values = dict(shown)
    assert values["Estimated focus"] == "1h 30m"
    assert values["Estimated focus rate"] == "90%"
    assert values["Distraction incidents"] == "12"
    assert values["Review attempts"] == "360"
    assert values["Messages delivered"] == "12"
    for tile in window._tiles:
        assert tile.caption.text() in tile.widget.accessibleName()
        assert tile.value.text() in tile.widget.accessibleName()


def test_rates_need_enough_study_time(app: Any, source: Source) -> None:
    source.rows = [row(TODAY, focused=100.0, distracted=20.0)]
    win = ReportWindow(None, source.hooks())
    try:
        values = {t.caption.text(): (t.value.text(), t.detail.text()) for t in win._tiles}
        assert values["Estimated focus rate"] == ("—", "Needs 5 minutes of study time.")
        assert values["Distractions per study hour"][0] == "—"
        assert "No comparison yet" in win._comparison.text()
    finally:
        win.close()


def test_comparison_with_the_previous_period(window: ReportWindow, source: Source) -> None:
    window.set_period(Period.LAST_7_DAYS)
    assert window._comparison.text() == (
        "Compared with the previous 7 days: focus rate no change, distractions per study "
        "hour no change."
    )
    source.rows = [r for r in source.rows if r.local_date != TODAY - timedelta(days=9)]
    window.refresh()
    assert "No comparison yet" in window._comparison.text(), "nothing in the previous week"
    window.set_period(Period.ALL_TIME)
    assert not visible(window._comparison)


def test_breakdown_responses_and_learning(window: ReportWindow, source: Source) -> None:
    bars = {kind: bar.value() for kind, (_text, bar) in window._kind_rows.items()}
    assert bars == {FL: 75, IA: 25, DistractionKind.PHONE: 0}
    phone_row, phone_bar = window._optional_rows[DistractionKind.PHONE]
    assert not phone_row.isVisible()  # no phone data: no phone row
    assert not phone_bar.isVisible()
    assert not window._phone.isVisible()
    assert window._kind_rows[FL][0].text() == "9 episodes · 7m 30s"
    assert window._resume.text() == "Back to reviewing: median 30s (5 samples)."
    assert "median 15s (5 samples)" in window._return.text()
    question_text, question_bar = window._learning_rows[ReviewPhase.QUESTION]
    assert question_text.text().startswith("Learning: 0 of 20 timings")
    assert visible(question_bar)
    for _ in range(30):
        source.history.add(ReviewPhase.QUESTION, 8.0)
    window.refresh()
    assert window._learning_rows[ReviewPhase.QUESTION][0].text().startswith("Threshold 25 s")


def test_too_few_responses_say_so(window: ReportWindow, source: Source) -> None:
    source.responses = source.responses[:2]
    window.refresh()
    assert window._resume.text() == "Back to reviewing: not enough data yet (2 of 5 needed)."


# -- Empty, off and broken states ----------------------------------------------------------------


def test_analytics_off_with_no_data_explains_how_to_turn_them_on(app: Any, source: Source) -> None:
    source.rows, source.responses = [], []
    source.collecting = source.stored = False
    win = ReportWindow(None, source.hooks())
    try:
        assert visible(win._empty)
        assert not visible(win._metrics)
        assert win._empty_title.text() == "Focus analytics are off"
        assert visible(win._empty_settings)
        win._empty_settings.click()
        assert source.settings_opened == 1
        assert not win._export_button.isEnabled()
        assert not visible(win._banner)
    finally:
        win.close()


def test_an_empty_period_while_recording(window: ReportWindow, source: Source) -> None:
    source.rows = [row(TODAY - timedelta(days=20))]
    window.refresh()
    assert window._empty_title.text() == "No review sessions in this period"
    assert not visible(window._empty_settings)


def test_saved_data_with_analytics_off_is_labelled(window: ReportWindow, source: Source) -> None:
    source.collecting = False
    source.problem = "Earlier focus data couldn't be read and was set aside."
    window.refresh()
    assert visible(window._banner)
    text = window._banner_text.text()
    assert "set aside" in text
    assert "new sessions aren't recorded" in text


def test_unreadable_data(window: ReportWindow, source: Source) -> None:
    source.broken = True
    window.refresh()
    assert window._empty_title.text() == "The report isn't available"
    assert "couldn't be read" in window._empty_text.text()
    assert visible(window._learning_rows[ReviewPhase.QUESTION][0]), "learning still shown"


def test_incomplete_sessions_are_mentioned(window: ReportWindow, source: Source) -> None:
    source.rows[0] = SessionRow(**{**source.rows[0].__dict__, "status": SessionStatus.INCOMPLETE})
    window.refresh()
    assert "1 ended unexpectedly and count up to their last save" in window._subtitle.text()


# -- Chart ---------------------------------------------------------------------------------------


def test_trend_chart_per_day_with_keyboard_access(app: Any, window: ReportWindow) -> None:
    chart = window._chart
    assert visible(window._trend_section)
    assert len(chart.buckets) == 7
    assert chart.accessibleDescription().startswith("7 bars.")
    chart.setFocus()

    def press(key: Any) -> None:
        chart.keyPressEvent(
            qt.QKeyEvent(qt.QEvent.Type.KeyPress, key, qt.Qt.KeyboardModifier.NoModifier)
        )

    press(qt.Qt.Key.Key_Right)
    assert chart.details.text() == (
        "Wed 4 Mar 2026: 0s estimated focus, 0s detected distraction, 0 incidents."
    ), "days without sessions still have a bar"
    press(qt.Qt.Key.Key_End)
    assert chart.details.text().startswith("Tue 10 Mar 2026: 30m 00s estimated focus")
    press(qt.Qt.Key.Key_Left)
    assert chart.details.text().startswith("Mon 9 Mar 2026")
    assert not chart.grab().isNull()
    window.set_period(Period.TODAY)
    assert not visible(window._trend_section), "no trend for a single day"


def test_chart_paints_with_no_study_time(app: Any, source: Source) -> None:
    source.rows = [row(TODAY, focused=0.0, distracted=0.0)]
    win = ReportWindow(None, source.hooks())
    try:
        assert not win._chart.grab().isNull()
    finally:
        win.close()


# -- Actions, lifecycle, layout --------------------------------------------------------------------


def test_export_writes_through_the_add_on(
    window: ReportWindow, source: Source, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(data_actions, "choose_export_path", lambda _p: tmp_path / "out.csv")
    assert window._export_button.isEnabled()
    window._export_button.click()
    assert source.exported == [tmp_path / "out.csv"]
    assert window._status.text() == "Exported 4 sessions to out.csv."
    monkeypatch.setattr(data_actions, "choose_export_path", lambda _p: None)
    window._export_button.click()
    assert len(source.exported) == 1, "cancelled"


def test_enter_closes_and_the_page_is_known(window: ReportWindow) -> None:
    """Buttons in the page never take Enter; the button box keeps Qt's defaults, so
    Enter closes the report, as it always has. The window keeps its scroll area
    rather than looking it up (a child search can return a stale wrapper)."""
    page_buttons = [
        w
        for w in qt_layout.laid_out(_area(window).widget(), hidden=True)
        if isinstance(w, qt.QPushButton)
    ]
    assert page_buttons  # Open Settings (in the empty state)
    assert not any(p.autoDefault() for p in page_buttons)
    box = qt_layout.button_box(window)
    close = box.button(qt.QDialogButtonBox.StandardButton.Close)
    assert close is not None
    assert close.autoDefault()
    del close
    assert any(w is window._area for w in qt_layout.laid_out(window.dialog)), "it's the page"


def test_closing_reports_once(window: ReportWindow, source: Source) -> None:
    window.close()
    window.close()
    assert source.closed == 1
    assert not window.is_open


def _area(window: ReportWindow) -> Any:
    return window._area


def _resize(app: Any, window: ReportWindow, width: int, height: int = 700) -> None:
    window.dialog.resize(max(width, window.dialog.minimumWidth()), height)
    app.processEvents()
    app.processEvents()  # the tiles reflow, then the page settles


def _width_for_columns(window: ReportWindow, columns: int) -> int:
    """A window width at which ``columns`` tiles fit side by side, from the tiles'
    own minimum widths (which depend on the platform's fonts and style)."""
    tile = max(
        report_window.TILE_MIN_WIDTH, *(t.widget.minimumSizeHint().width() for t in window._tiles)
    )
    spacing = window._tile_grid.horizontalSpacing()
    margins = window._content.contentsMargins()
    content = columns * tile + (columns - 1) * spacing + margins.left() + margins.right()
    chrome = window.dialog.width() - _area(window).viewport().width()
    return int(content + chrome + 4)


def _tiles_fit(window: ReportWindow) -> None:
    """The most columns that fit: wider ones would squeeze the tiles."""
    area = _area(window)
    assert qt_layout.clipped(area) == []
    width = area.viewport().width()
    assert window.tile_columns == window._columns_for(width)
    for tile in window._tiles:
        assert tile.widget.width() >= tile.widget.minimumSizeHint().width()


def test_fits_small_screens_and_reflows(app: Any, window: ReportWindow) -> None:
    _resize(app, window, _width_for_columns(window, 4))
    assert window.tile_columns == 4
    _tiles_fit(window)
    _resize(app, window, window.dialog.minimumWidth())
    assert window.tile_columns < 4
    _tiles_fit(window)
    area = _area(window)
    assert area.horizontalScrollBarPolicy() == qt.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
    assert visible(window._more), "clipped content is discoverable"
    window._more.click()
    bar = area.verticalScrollBar()
    assert bar is not None
    assert bar.value() > 0
    screen = window.dialog.screen()
    assert screen is not None
    assert window.dialog.minimumWidth() <= screen.availableGeometry().width()
    assert report_window.MINIMUM_SIZE == (420, 360)


def test_dark_palette_keeps_text_readable(app: Any, source: Source) -> None:
    original = app.palette()
    dark = qt.QPalette(original)
    for role, value in (
        (qt.QPalette.ColorRole.Window, 0x2C2C2C),
        (qt.QPalette.ColorRole.WindowText, 0xEEEEEE),
        (qt.QPalette.ColorRole.Base, 0x1E1E1E),
        (qt.QPalette.ColorRole.Text, 0xEEEEEE),
    ):
        dark.setColor(role, qt.QColor(value))
    app.setPalette(dark)
    try:
        win = ReportWindow(None, source.hooks())
        win.show()
        assert win.dialog.palette().window().color().lightness() < 100
        assert win._tiles[0].value.palette().windowText().color().lightness() > 200
        assert not win._chart.grab().isNull()
        win.close()
    finally:
        app.setPalette(original)


# -- Larger text (Windows CI found this; also large system fonts) ----------------------------------


@pytest.fixture
def large_text(app: Any) -> Iterator[None]:
    original = qt.QFont(app.font())
    bigger = qt.QFont(original)
    bigger.setPointSizeF(original.pointSizeF() * 1.6)
    app.setFont(bigger)
    yield
    app.setFont(original)


def test_tiles_reflow_from_the_visible_width_with_large_text(
    app: Any, source: Source, large_text: None
) -> None:
    """Choosing columns from the page's own width kept four columns forever once
    four columns were wider than the threshold (seen with Windows' larger text)."""
    win = ReportWindow(None, source.hooks())
    win.show()
    try:
        _resize(app, win, _width_for_columns(win, 4))
        assert win.tile_columns == 4
        _tiles_fit(win)
        _resize(app, win, win.dialog.minimumWidth())
        assert win.tile_columns < 4
        _tiles_fit(win)
    finally:
        win.close()


@pytest.mark.parametrize("scale", [1.0, 1.6])
def test_repeated_resizing_keeps_the_most_columns_that_fit(
    app: Any, source: Source, scale: float
) -> None:
    original = qt.QFont(app.font())
    bigger = qt.QFont(original)
    bigger.setPointSizeF(original.pointSizeF() * scale)
    app.setFont(bigger)
    win = ReportWindow(None, source.hooks())
    win.show()
    try:
        four, two = _width_for_columns(win, 4), _width_for_columns(win, 2)
        minimum = win.dialog.minimumWidth()
        for width in (four, minimum, two, four + 200, two - 30, minimum, four, minimum + 10):
            _resize(app, win, width)
            _tiles_fit(win)
        _resize(app, win, four)
        assert win.tile_columns == 4, "back to four once there is room"
    finally:
        win.close()
        app.setFont(original)


@pytest.mark.parametrize("style_name", qt_layout.offscreen_styles())
def test_every_qt_style_fits_large_text_at_the_minimum_size(
    app: Any, source: Source, large_text: None, style_name: str
) -> None:
    previous = app.style().name()
    app.setStyle(style_name)
    win = ReportWindow(None, source.hooks())
    win.show()
    try:
        _resize(app, win, win.dialog.minimumWidth())
        _tiles_fit(win)
    finally:
        win.close()
        app.setStyle(previous)


def test_phone_numbers_are_described_apart_from_the_desktops() -> None:
    from dataclasses import replace

    from anki_bully.core.report import Totals, totals

    plain = row(TODAY)
    assert report_window.describe_phone(totals([plain])) == ""
    phone = replace(
        plain,
        distracted_by_kind={**plain.distracted_by_kind, DistractionKind.PHONE: 90.0},
        episodes={**plain.episodes, DistractionKind.PHONE: 2},
        phone_monitored_seconds=1200.0,
        phone_thresholds=3,
        phone_max_used_seconds=120,
        phone_nudges=2,
    )
    text = report_window.describe_phone(totals([phone]))
    assert isinstance(totals([phone]), Totals)
    assert text.startswith("Phone companion: ")
    assert "watched 20m" in text
    assert "2 episodes" in text
    assert "3 times" in text
    assert "highest 2m" in text
    assert "2 reminders" in text
