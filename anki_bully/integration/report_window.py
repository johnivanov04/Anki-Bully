"""The Focus Report (Tools → Anki Bully → Focus Report…), a native Qt window.

Shows a period's saved focus analytics (``docs/ANALYTICS.md``) and where
adaptive learning stands. All numbers come from
:func:`~..core.report.build_report`; this module only presents them.

Design notes (the Phase 4.1 lessons):

- **Theme.** Native widgets. The trend chart is painted only with the
  window's palette roles (highlight, text, mid), never fixed colors, so it
  follows Anki's light and dark themes. Distraction bars are hatched, so the
  two series differ without relying on color.
- **Hierarchy.** Bold headings, large bold values, smaller descriptions, all
  derived from the window font.
- **Honesty.** Every value says what it is ("estimated", "detected").
  Undefined values show "—" with the reason (not enough study time yet), and
  incomplete sessions are counted and explained.
- **Small screens.** The window fits the screen, the content scrolls
  vertically with a "More below" button, and the summary tiles reflow from
  four columns to two or one.
- **Keyboard.** Period tabs have mnemonics; the chart takes focus and the
  arrow keys step through its bars, with each bar's numbers in a label
  below it (also read by screen readers).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING, Any

from aqt.qt import (
    QBrush,
    QDialog,
    QDialogButtonBox,
    QFont,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QKeyEvent,
    QLabel,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPalette,
    QPen,
    QProgressBar,
    QPushButton,
    QRectF,
    QSize,
    QSizePolicy,
    QStyle,
    Qt,
    QTabBar,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from ..core.analytics import Category, ResponseOutcome
from ..core.common import ReviewPhase
from ..core.distraction import DistractionKind
from ..core.report import (
    MIN_RATE_SECONDS,
    MIN_RESPONSE_SAMPLES,
    PERIOD_LABELS,
    LearningSummary,
    Period,
    Report,
    Totals,
    TrendBucket,
    format_change,
    format_duration,
    format_number,
    format_percent,
)
from . import data_actions
from .layout import (
    PAGE_MARGINS,
    SPACING,
    FitChrome,
    Reflow,
    WrapPushButton,
    apply_size,
    fit_minimum_width,
    heading_font,
    note_font,
    release_when_destroyed,
    scroll_with_more,
    section,
    set_tip,
)

if TYPE_CHECKING:
    from .addon import ReportHooks
    from .analytics import DataStatus, ReportResult

WINDOW_TITLE = "Focus Report"
PREFERRED_SIZE = (680, 620)
MINIMUM_SIZE = (420, 360)
DEFAULT_PERIOD = Period.LAST_7_DAYS
TAB_TEXT = {
    Period.TODAY: "&Today",
    Period.LAST_7_DAYS: "Last &7 days",
    Period.LAST_30_DAYS: "Last &30 days",
    Period.ALL_TIME: "A&ll time",
}
KIND_LABELS = {
    DistractionKind.FOCUS_LOSS: "Switched away from Anki",
    DistractionKind.INACTIVITY: "No review activity (inactivity)",
    DistractionKind.PHONE: "Picked phone apps (Android companion)",
}
OPTIONAL_KINDS = {DistractionKind.PHONE}
"""Rows shown only for periods with that kind's data (most people have no phone paired)."""
PHASE_LABELS = {ReviewPhase.QUESTION: "Questions", ReviewPhase.ANSWER: "Answers"}
TILE_MIN_WIDTH = 150
VALUE_SCALE = 1.55
TITLE_SCALE = 1.2
CAVEAT = (
    "Estimates from review activity and whether Anki is in front. They don't measure "
    "attention: a hard card can look like inactivity, and looking something up can look "
    "like switching away."
)
RESPONSE_CAVEAT = "Timing only: this doesn't show that a message caused you to resume."


@dataclass(frozen=True)
class TileValue:
    caption: str
    value: str
    detail: str = ""
    tip: str = ""


class _Tile:
    """One summary value: caption, large value, short detail (by composition)."""

    def __init__(self, value_font: QFont, small_font: QFont) -> None:
        frame = QFrame()
        frame.setFrameShape(QFrame.Shape.StyledPanel)
        frame.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.widget = frame
        column = QVBoxLayout(frame)
        column.setContentsMargins(10, 8, 10, 8)
        column.setSpacing(2)
        self.caption = QLabel()
        self.caption.setFont(small_font)
        self.caption.setWordWrap(True)
        self.value = QLabel()
        self.value.setFont(value_font)
        self.value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.detail = QLabel()
        self.detail.setFont(small_font)
        self.detail.setWordWrap(True)
        for label in (self.caption, self.value, self.detail):
            column.addWidget(label)
        column.addStretch(1)

    def show_value(self, tile: TileValue) -> None:
        self.caption.setText(tile.caption)
        self.value.setText(tile.value)
        self.detail.setText(tile.detail)
        self.detail.setVisible(bool(tile.detail))
        self.widget.setAccessibleName(f"{tile.caption}: {tile.value}")
        set_tip(self.widget, " ".join(t for t in (tile.detail, tile.tip) if t))


class TrendChart(QWidget):  # type: ignore[misc, unused-ignore]
    """Stacked bars of estimated focus and detected distraction per day (or week)."""

    def __init__(self, small_font: QFont) -> None:
        super().__init__()
        self._buckets: tuple[TrendBucket, ...] = ()
        self._selected: int | None = None
        self._small = small_font
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumHeight(140)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Study trend chart")
        self.details = QLabel()
        self.details.setFont(small_font)
        self.details.setWordWrap(True)
        self.details.setAccessibleName("Selected bar")

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt API name)
        return QSize(400, 160)

    @property
    def buckets(self) -> tuple[TrendBucket, ...]:
        return self._buckets

    def set_buckets(self, buckets: tuple[TrendBucket, ...]) -> None:
        self._buckets = buckets
        self._selected = None
        total = sum(b.focused_seconds + b.distracted_seconds for b in buckets)
        busiest = max(buckets, key=lambda b: b.focused_seconds, default=None)
        summary = f"{len(buckets)} bars. Total study {format_duration(total)}."
        if busiest is not None and busiest.focused_seconds > 0:
            summary += (
                f" Most estimated focus: {_bucket_name(busiest)}, "
                f"{format_duration(busiest.focused_seconds)}."
            )
        set_tip(self, summary + " Use the arrow keys to read each bar.")
        self.details.setText("Hover over a bar, or use the arrow keys, to see its numbers.")
        self.update()

    def select(self, index: int | None) -> None:
        if not self._buckets or index is None:
            self._selected = None
        else:
            self._selected = max(0, min(index, len(self._buckets) - 1))
            self.details.setText(_describe_bucket(self._buckets[self._selected]))
        self.update()

    # -- Painting ---------------------------------------------------------------------------

    def _plot_area(self) -> QRectF:
        metrics = self.fontMetrics()
        top = metrics.height() + 8  # legend
        bottom = metrics.height() + 6  # date labels
        return QRectF(4, top, max(1, self.width() - 8), max(1, self.height() - top - bottom))

    def _bar_rect(self, index: int) -> QRectF:
        area = self._plot_area()
        count = max(1, len(self._buckets))
        slot = area.width() / count
        width = max(2.0, min(slot * 0.7, 48.0))
        left = area.left() + slot * index + (slot - width) / 2
        return QRectF(left, area.top(), width, area.height())

    def paintEvent(self, event: QPaintEvent | None) -> None:  # noqa: N802 (Qt API name)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        text = palette.color(QPalette.ColorRole.WindowText)
        # The active accent even while the window is in the background (macOS greys the
        # inactive highlight, which made the bars faint).
        focus_color = palette.color(QPalette.ColorGroup.Active, QPalette.ColorRole.Highlight)
        grid = palette.color(QPalette.ColorRole.Mid)
        painter.setFont(self._small)
        metrics = painter.fontMetrics()
        area = self._plot_area()
        # Legend.
        x = area.left()
        for label, brush in (
            ("Estimated focus", QBrush(focus_color)),
            ("Detected distraction", QBrush(text, Qt.BrushStyle.BDiagPattern)),
        ):
            box = QRectF(x, 2, metrics.height() - 4, metrics.height() - 4)
            painter.setPen(QPen(text, 1))
            painter.setBrush(brush)
            painter.drawRect(box)
            painter.setPen(text)
            painter.drawText(int(box.right() + 4), int(box.bottom()), label)
            x = box.right() + 12 + metrics.horizontalAdvance(label)
        # Baseline.
        painter.setPen(QPen(grid, 1))
        painter.drawLine(
            int(area.left()), int(area.bottom()), int(area.right()), int(area.bottom())
        )
        peak = max((b.focused_seconds + b.distracted_seconds for b in self._buckets), default=0.0)
        if peak <= 0:
            painter.setPen(text)
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, "No study time in this period")
            painter.end()
            return
        painter.setPen(text)
        peak_label = f"Max {format_duration(peak)}"
        painter.drawText(
            int(area.right() - metrics.horizontalAdvance(peak_label)),
            int(metrics.height() - 4),
            peak_label,
        )
        for index, bucket in enumerate(self._buckets):
            slot = self._bar_rect(index)
            focus_h = area.height() * bucket.focused_seconds / peak
            distracted_h = area.height() * bucket.distracted_seconds / peak
            focus_rect = QRectF(slot.left(), area.bottom() - focus_h, slot.width(), focus_h)
            distracted_rect = QRectF(
                slot.left(), focus_rect.top() - distracted_h, slot.width(), distracted_h
            )
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QBrush(focus_color))
            painter.drawRect(focus_rect)
            if distracted_h > 0:
                painter.setPen(QPen(text, 1))
                painter.setBrush(QBrush(text, Qt.BrushStyle.BDiagPattern))
                painter.drawRect(distracted_rect)
            if index == self._selected:
                painter.setPen(QPen(text, 2, Qt.PenStyle.DotLine))
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(slot.adjusted(-3, -3, 3, 3))
        # Date labels: first, middle and last.
        painter.setPen(text)
        if self._buckets:
            picks = sorted({0, len(self._buckets) // 2, len(self._buckets) - 1})
            for index in picks:
                slot = self._bar_rect(index)
                label = _short_date(self._buckets[index].first)
                width = metrics.horizontalAdvance(label)
                left = min(max(slot.center().x() - width / 2, 0), self.width() - width)
                painter.drawText(int(left), int(self.height() - 2), label)
        painter.end()

    # -- Interaction ------------------------------------------------------------------------

    def index_at(self, x: float) -> int | None:
        if not self._buckets:
            return None
        area = self._plot_area()
        if not area.left() <= x <= area.right():
            return None
        index = int((x - area.left()) / (area.width() / len(self._buckets)))
        return min(index, len(self._buckets) - 1)

    def mouseMoveEvent(self, event: QMouseEvent | None) -> None:  # noqa: N802 (Qt API name)
        if event is None:
            return
        index = self.index_at(event.position().x())
        if index is not None:
            self.select(index)
            QToolTip.showText(event.globalPosition().toPoint(), self.details.text(), self)

    def keyPressEvent(self, event: QKeyEvent | None) -> None:  # noqa: N802 (Qt API name)
        if event is None or not self._buckets:
            super().keyPressEvent(event)
            return
        current = self._selected
        if event.key() == Qt.Key.Key_Right:
            self.select(0 if current is None else current + 1)
        elif event.key() == Qt.Key.Key_Left:
            self.select(len(self._buckets) - 1 if current is None else current - 1)
        elif event.key() == Qt.Key.Key_Home:
            self.select(0)
        elif event.key() == Qt.Key.Key_End:
            self.select(len(self._buckets) - 1)
        else:
            super().keyPressEvent(event)


class ReportWindow:
    """Built by composition (it holds a ``QDialog``), like the settings window."""

    def __init__(self, parent: Any, hooks: ReportHooks) -> None:
        self._hooks = hooks
        self._open = True
        self._report: Report | None = None
        self._columns = 0

        dialog = QDialog(parent)
        self._dialog = dialog
        dialog.setWindowTitle(WINDOW_TITLE)
        dialog.setModal(False)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setSizeGripEnabled(True)
        apply_size(dialog, PREFERRED_SIZE, MINIMUM_SIZE)
        FitChrome(dialog, dialog.minimumHeight())  # owned by the dialog
        dialog.finished.connect(self._on_finished)
        release_when_destroyed(self, dialog)
        self._heading_font = heading_font(dialog)
        self._title_font = heading_font(dialog, TITLE_SCALE)
        self._value_font = heading_font(dialog, VALUE_SCALE)
        self._note_font = note_font(dialog)

        layout = QVBoxLayout(dialog)
        layout.setSpacing(SPACING)
        self._tabs = QTabBar()
        self._periods = list(TAB_TEXT)
        for period in self._periods:
            self._tabs.addTab(TAB_TEXT[period])
        self._tabs.setAccessibleName("Period")
        # Scroll arrows rather than a window too wide for the tabs (large text).
        self._tabs.setUsesScrollButtons(True)
        tab_row = QHBoxLayout()
        tab_row.addStretch(1)
        tab_row.addWidget(self._tabs)
        tab_row.addStretch(1)
        layout.addLayout(tab_row)

        self._banner, self._banner_text = self._make_banner()
        layout.addWidget(self._banner)

        content = QWidget()
        layout_content = QVBoxLayout(content)
        layout_content.setContentsMargins(*PAGE_MARGINS)
        layout_content.setSpacing(SPACING)
        self._content = content
        self._build_content(layout_content)
        container, self._more, self._area = scroll_with_more(
            content,
            self._note_font,
            "More of the report below. Click or scroll to see it.",
            on_resize=lambda width: self._reflow_tiles(width=width),
        )
        layout.addWidget(container, 1)

        self._status = QLabel()
        self._status.setWordWrap(True)
        self._status.setTextFormat(Qt.TextFormat.PlainText)  # may show a chosen file's name
        self._status.setFont(self._note_font)
        self._status.setAccessibleName("Status")
        layout.addWidget(self._status)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        export = QPushButton("E&xport CSV…")
        set_tip(export, "Save every recorded session of this profile as a CSV file.")
        export.clicked.connect(lambda _checked=False: self._export())
        settings = QPushButton("&Settings…")
        set_tip(settings, "Turn analytics on or off, delete data, or reset learned timings.")
        settings.clicked.connect(lambda _checked=False: self._hooks.open_settings())
        buttons.addButton(export, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.addButton(settings, QDialogButtonBox.ButtonRole.ActionRole)
        buttons.rejected.connect(dialog.reject)
        close = buttons.button(QDialogButtonBox.StandardButton.Close)
        if close is not None:
            close.clicked.connect(lambda _checked=False: dialog.reject())
        # The page's own button (Open Settings) is a WrapPushButton, which never
        # takes Enter; the box's buttons keep Qt's defaults (Enter closes). Never
        # findChildren(QPushButton): PyQt filters a dialog's children by their
        # Python wrappers, and a stale one (an object Qt deleted, its address
        # reused) passes for a button (Windows CI crashed on exactly that).
        self._export_button = export
        layout.addWidget(buttons)

        self._tabs.setCurrentIndex(self._periods.index(DEFAULT_PERIOD))
        self._tabs.currentChanged.connect(lambda _index: self.refresh())
        self.refresh()

    # -- Window lifecycle ------------------------------------------------------------------

    @property
    def is_open(self) -> bool:
        return self._open

    @property
    def dialog(self) -> QDialog:
        return self._dialog

    @property
    def report(self) -> Report | None:
        return self._report

    @property
    def period(self) -> Period:
        index: int = self._tabs.currentIndex()
        return self._periods[max(0, index)]

    def show(self) -> None:
        self._dialog.show()
        # The narrowest the report can get: tiles in one column, everything else at
        # its minimum. Fonts and styles differ by platform, so it's measured.
        if self._area is not None:
            self._reflow_tiles(columns=1)
            fit_minimum_width(self._dialog, [self._area], MINIMUM_SIZE[0])
        self._reflow_tiles(force=True)

    def bring_to_front(self) -> None:
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()
        self.refresh()

    def close(self) -> None:
        if self._open:
            self._dialog.reject()

    def set_period(self, period: Period) -> None:
        self._tabs.setCurrentIndex(self._periods.index(period))

    def _on_finished(self, _result: int) -> None:
        if self._open:
            self._open = False
            self._hooks.on_closed()

    # -- Content -----------------------------------------------------------------------------

    def _build_content(self, layout: QVBoxLayout) -> None:
        self._title = QLabel()
        self._title.setFont(self._title_font)
        self._title.setWordWrap(True)
        self._title.setAccessibleName("Report period")
        layout.addWidget(self._title)
        self._subtitle = self._note("")
        layout.addWidget(self._subtitle)

        self._empty = QWidget()
        empty_column = QVBoxLayout(self._empty)
        empty_column.setContentsMargins(0, 8, 0, 8)
        self._empty_title = QLabel()
        self._empty_title.setFont(self._heading_font)
        self._empty_title.setWordWrap(True)
        self._empty_text = QLabel()
        self._empty_text.setWordWrap(True)
        empty_settings = WrapPushButton("&Open Settings…")
        empty_settings.clicked.connect(lambda _checked=False: self._hooks.open_settings())
        self._empty_settings = empty_settings
        empty_column.addWidget(self._empty_title)
        empty_column.addWidget(self._empty_text)
        empty_column.addWidget(empty_settings, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(self._empty)

        self._metrics = QWidget()
        metrics = QVBoxLayout(self._metrics)
        metrics.setContentsMargins(0, 0, 0, 0)
        metrics.setSpacing(SPACING)
        self._tile_grid = QGridLayout()
        self._tile_grid.setSpacing(SPACING)
        self._tiles = [_Tile(self._value_font, self._note_font) for _ in range(8)]
        metrics.addLayout(self._tile_grid)
        self._comparison = self._note("")
        metrics.addWidget(self._comparison)

        self._trend_section = QWidget()
        trend = section(_column(self._trend_section), "Study trend", self._heading_font)
        self._chart = TrendChart(self._note_font)
        trend.addWidget(self._chart)
        trend.addWidget(self._chart.details)
        self._trend_note = self._note("")
        trend.addWidget(self._trend_note)
        metrics.addWidget(self._trend_section)

        kinds = section(metrics, "Distractions by type", self._heading_font)
        self._kind_rows: dict[DistractionKind, tuple[QLabel, QProgressBar]] = {}
        self._optional_rows: dict[DistractionKind, tuple[QWidget, QProgressBar]] = {}
        # Nested, like the grid it replaces: on macOS a progress bar's layout margin
        # would otherwise shorten the gap to the note below.
        rows = QVBoxLayout()
        rows.setSpacing(SPACING)
        for kind, label in KIND_LABELS.items():
            name = QLabel(label)
            name.setWordWrap(True)  # beside its value while it fits, else wrapped
            bar = QProgressBar()
            bar.setRange(0, 100)
            bar.setTextVisible(False)
            bar.setAccessibleName(f"{label}: share of detected distraction time")
            bar.setMaximumHeight(10)
            value = self._note("")  # wraps too, so it never sets the window's width
            # The value at the right of its name while both fit, else below it.
            row = Reflow([name, value], stretch=(1, 0), spacing=SPACING * 2, fit="minimum")
            rows.addWidget(row)
            rows.addWidget(bar)
            self._kind_rows[kind] = (value, bar)
            if kind in OPTIONAL_KINDS:
                self._optional_rows[kind] = (row, bar)
        kinds.addLayout(rows)
        self._kind_note = self._note(
            "Episodes are counted per detector, so one incident can include several. Time "
            "is counted once: while more than one applies, it goes to the phone, then to "
            "switching away."
        )
        kinds.addWidget(self._kind_note)
        # Phone companion (Phase 6C): only shown for periods that have phone data.
        self._phone = self._note("")
        self._phone.setAccessibleName("Phone companion")
        kinds.addWidget(self._phone)

        responses = section(metrics, "After a message", self._heading_font)
        self._resume = QLabel()
        self._resume.setWordWrap(True)
        self._return = QLabel()
        self._return.setWordWrap(True)
        self._outcomes = self._note("")
        responses.addWidget(self._resume)
        responses.addWidget(self._return)
        responses.addWidget(self._outcomes)
        responses.addWidget(self._note(RESPONSE_CAVEAT))
        layout.addWidget(self._metrics)

        learning = section(layout, "Learned timings", self._heading_font)
        self._learning_rows: dict[ReviewPhase, tuple[QLabel, QProgressBar]] = {}
        for phase, label in PHASE_LABELS.items():
            name = QLabel(label)
            name.setMinimumWidth(name.fontMetrics().horizontalAdvance("Questions") + 8)
            text = QLabel()
            text.setWordWrap(True)
            bar = QProgressBar()
            bar.setTextVisible(False)
            bar.setMaximumWidth(120)
            bar.setMaximumHeight(10)
            bar.setAccessibleName(f"{label}: learning progress")
            # Side by side while it fits, else stacked (large text, narrow window).
            learning.addWidget(
                Reflow(
                    [name, text, bar],
                    stretch=(0, 1, 0),
                    spacing=SPACING * 2,
                    fit="minimum",
                    vertical="fill",  # like the box layout it replaces
                )
            )
            self._learning_rows[phase] = (text, bar)
        self._learning_note = self._note("")
        learning.addWidget(self._learning_note)

        layout.addSpacing(SPACING)
        self._footnote = self._note(CAVEAT)
        layout.addWidget(self._footnote)
        layout.addStretch(1)

    def refresh(self) -> None:
        """Reload the selected period (and learned timings) from the add-on."""
        period = self.period
        self._status.setText("")
        result = self._hooks.load_report(period)
        status = self._hooks.data.status()
        self._report = result.report
        self._export_button.setEnabled(status is not None and status.analytics_stored)
        self._show_banner(result, status)
        self._title.setText(PERIOD_LABELS[period])
        self._show_learning(self._hooks.data.learning())
        report = result.report
        if report is None:
            self._show_empty(
                "The report isn't available",
                result.problem or "Your focus data couldn't be read.",
                settings=False,
            )
            self._subtitle.setText("")
            return
        self._subtitle.setText(_describe_span(report))
        if report.empty:
            collecting = status is not None and status.analytics_on
            if collecting:
                self._show_empty(
                    "No review sessions in this period",
                    "Sessions you review with analytics on appear here.",
                    settings=False,
                )
            else:
                self._show_empty(
                    "Focus analytics are off",
                    "Turn on “Save focus analytics” in Settings (Your data tab) to "
                    "see your estimated focus, distractions and trends here. Everything "
                    "stays on this computer.",
                    settings=True,
                )
            return
        self._empty.setVisible(False)
        self._metrics.setVisible(True)
        self._show_metrics(report)

    # -- Sections ------------------------------------------------------------------------------

    def _show_empty(self, title: str, text: str, *, settings: bool) -> None:
        self._empty_title.setText(title)
        self._empty_text.setText(text)
        self._empty_settings.setVisible(settings)
        self._empty.setVisible(True)
        self._metrics.setVisible(False)

    def _show_banner(self, result: ReportResult, status: DataStatus | None) -> None:
        notes = []
        if result.problem and result.report is not None:
            notes.append(result.problem)
        if status is not None and not status.analytics_on and status.analytics_stored:
            notes.append(
                "Analytics are off: this is your saved data, and new sessions aren't recorded."
            )
        self._banner_text.setText(" ".join(notes))
        self._banner.setVisible(bool(notes))

    def _show_metrics(self, report: Report) -> None:
        for tile, value in zip(self._tiles, tile_values(report), strict=True):
            tile.show_value(value)
        self._reflow_tiles(force=True)
        comparison = report.comparison
        if comparison is not None:
            self._comparison.setText(
                f"Compared with {comparison.previous_label}: focus rate "
                f"{format_change(comparison.focus_rate_points, 'pts', 0)}, distractions per "
                f"study hour {format_change(comparison.per_hour_change)}."
            )
        elif report.period is Period.ALL_TIME:
            self._comparison.setText("")
        else:
            self._comparison.setText(
                "No comparison yet: both periods need at least 15 minutes of study time."
            )
        self._comparison.setVisible(bool(self._comparison.text()))
        self._trend_section.setVisible(bool(report.trend))
        if report.trend:
            self._chart.set_buckets(report.trend)
            weekly = report.trend[0].first != report.trend[0].last
            self._trend_note.setText("One bar per week." if weekly else "One bar per day.")
        totals = report.totals
        distracted = totals.time(Category.DISTRACTED)
        for kind, (row, optional_bar) in self._optional_rows.items():
            shown = bool(totals.episodes.get(kind) or totals.distracted_by_kind.get(kind))
            row.setVisible(shown)
            optional_bar.setVisible(shown)
        for kind, (amount, bar) in self._kind_rows.items():
            seconds = totals.distracted_by_kind.get(kind, 0.0)
            episodes = totals.episodes.get(kind, 0)
            amount.setText(f"{_plural(episodes, 'episode')} · {format_duration(seconds)}")
            bar.setValue(round(100 * seconds / distracted) if distracted > 0 else 0)
        self._phone.setText(describe_phone(totals))
        self._phone.setVisible(bool(self._phone.text()))
        summary = report.responses
        if summary.resume_median is not None:
            self._resume.setText(
                f"Back to reviewing: median {format_duration(summary.resume_median)} "
                f"({_plural(summary.resumed, 'sample')})."
            )
        else:
            self._resume.setText(
                f"Back to reviewing: not enough data yet ({summary.resumed} of "
                f"{MIN_RESPONSE_SAMPLES} needed)."
            )
        if summary.return_median is not None:
            self._return.setText(
                f"Back to Anki after a message while you were away: median "
                f"{format_duration(summary.return_median)} ({_plural(summary.returned, 'sample')})."
            )
        else:
            self._return.setText(
                "Back to Anki after a message while you were away: not enough data yet "
                f"({summary.returned} of {MIN_RESPONSE_SAMPLES} needed)."
            )
        other = [
            f"{count} {text}"
            for outcome, text in (
                (ResponseOutcome.SUPERSEDED, "by another distraction"),
                (ResponseOutcome.BREAK, "by a break"),
                (ResponseOutcome.SESSION_ENDED, "by leaving review"),
            )
            if (count := summary.outcomes.get(outcome, 0))
        ]
        self._outcomes.setText("Ended before reviewing: " + ", ".join(other) + "." if other else "")
        self._outcomes.setVisible(bool(other))

    def _show_learning(self, learning: LearningSummary) -> None:
        for phase in learning.phases:
            text, bar = self._learning_rows[phase.phase]
            if not learning.adaptive_on:
                text.setText(f"Learning is off: fixed {_seconds(phase.threshold_seconds)}.")
                bar.setVisible(False)
            elif phase.learned:
                text.setText(
                    f"Threshold {_seconds(phase.threshold_seconds)}, learned from "
                    f"{phase.samples} timings."
                )
                bar.setVisible(False)
            else:
                text.setText(
                    f"Learning: {phase.samples} of {phase.needed} timings. Until then, the "
                    f"fixed {_seconds(phase.threshold_seconds)} applies."
                )
                bar.setRange(0, phase.needed)
                bar.setValue(min(phase.samples, phase.needed))
                bar.setVisible(True)
        self._learning_note.setText(
            "Kept between sessions and restarts."
            if learning.saved
            else "Kept in memory only: they start over when Anki restarts. Settings → Your "
            "data can keep them."
        )

    def _reflow_tiles(
        self, *, force: bool = False, columns: int | None = None, width: int | None = None
    ) -> None:
        if columns is None:
            # From the visible width, not the page's: the page can't get narrower
            # than the current columns need, so it would keep them forever.
            if width is None:
                area = getattr(self, "_area", None)
                viewport = area.viewport() if area is not None else None
                width = viewport.width() if viewport is not None else self._content.width()
            columns = self._columns_for(width)
        if columns == self._columns and not force:
            return
        self._columns = columns
        for tile in self._tiles:
            self._tile_grid.removeWidget(tile.widget)
        for index, tile in enumerate(self._tiles):
            self._tile_grid.addWidget(tile.widget, index // columns, index % columns)
        for column in range(4):
            self._tile_grid.setColumnStretch(column, 1 if column < columns else 0)
        layout = self._content.layout()
        if layout is not None:
            layout.activate()  # the new minimum, before the scroll area sizes the page

    def _columns_for(self, width: int) -> int:
        """The most columns (4, 2 or 1) that fit ``width``: at least
        :data:`TILE_MIN_WIDTH` each, and never narrower than the tiles need
        (which depends on the platform's fonts)."""
        margins = self._content.contentsMargins()
        available = width - margins.left() - margins.right()
        spacing = max(0, self._tile_grid.horizontalSpacing())
        needed = max(TILE_MIN_WIDTH, *(t.widget.minimumSizeHint().width() for t in self._tiles))
        for columns in (4, 2):
            if columns * needed + (columns - 1) * spacing <= available:
                return columns
        return 1

    @property
    def tile_columns(self) -> int:
        return self._columns

    # -- Actions -------------------------------------------------------------------------------

    def _export(self) -> None:
        self._status.setText("")  # never leave an earlier result next to a new attempt
        self._status.setText(data_actions.export_csv(self._dialog, self._hooks.data))

    # -- Helpers -------------------------------------------------------------------------------

    def _note(self, text: str) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setFont(self._note_font)
        return label

    def _make_banner(self) -> tuple[QWidget, QLabel]:
        banner = QWidget()
        row = QHBoxLayout(banner)
        row.setContentsMargins(0, 0, 0, 0)
        icon = QLabel()
        style = self._dialog.style()
        if style is not None:
            pixmap = style.standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation).pixmap(
                18, 18
            )
            icon.setPixmap(pixmap)
        text = QLabel()
        text.setWordWrap(True)
        text.setAccessibleName("Notice")
        row.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(text, 1)
        banner.setVisible(False)
        return banner, text


def _column(widget: QWidget) -> QVBoxLayout:
    column = QVBoxLayout(widget)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(SPACING)
    return column


def tile_values(report: Report) -> list[TileValue]:
    """The eight summary tiles, in display order (shared with tests)."""
    t = report.totals
    reliable = t.rates_reliable
    need = f"Needs {round(MIN_RATE_SECONDS / 60)} minutes of study time."
    eligible = t.eligible_seconds
    delivered = (
        f"of {t.interventions} attempted" if t.interventions != t.interventions_confirmed else ""
    )
    return [
        TileValue(
            "Study time",
            format_duration(eligible),
            f"In {_plural(t.sessions, 'session')}, not counting breaks.",
            "Review-session time minus breaks, time in other Anki windows, and time Anki was busy.",
        ),
        TileValue(
            "Estimated focus",
            format_duration(t.time(Category.FOCUSED)),
            "Study time with no distraction detected.",
            "An estimate, not measured attention.",
        ),
        TileValue(
            "Estimated focus rate",
            format_percent(t.focus_rate) if reliable else "—",
            "" if reliable else need,
            "Estimated focus divided by study time.",
        ),
        TileValue(
            "Longest focus streak",
            format_duration(t.longest_focus_seconds),
            "Estimated, within one session.",
        ),
        TileValue(
            "Distraction incidents",
            str(t.incidents),
            "Detected, not proven.",
            "Overlapping detections (switching away and inactivity) count as one incident.",
        ),
        TileValue(
            "Distractions per study hour",
            format_number(t.distractions_per_hour) if reliable else "—",
            "" if reliable else need,
        ),
        TileValue(
            "Review attempts",
            str(t.review_attempts),
            "Cards graded. Repeats count again.",
            "Counts grading actions, not cards learned or mastered.",
        ),
        TileValue(
            "Messages delivered",
            str(t.interventions_confirmed),
            delivered,
            "Messages a notice, notification or voice confirmed. Previews never count.",
        ),
    ]


def describe_phone(totals: Totals) -> str:
    """The phone companion's numbers, kept apart from the desktop's (empty without them).

    Android time is a detected duration; iPhone reports are only counts of usage
    totals reached (iOS can't say when phone use stopped), never a duration.
    """
    if not totals.has_phone_data:
        return ""
    parts = []
    episodes = totals.episodes.get(DistractionKind.PHONE, 0)
    if totals.phone_monitored_seconds or episodes:
        phone_time = totals.distracted_by_kind.get(DistractionKind.PHONE, 0.0)
        parts.append(
            f"Android phone watched {format_duration(totals.phone_monitored_seconds)} of "
            f"your review time and detected {_plural(episodes, 'episode')} "
            f"({format_duration(phone_time)})."
        )
    if totals.phone_thresholds:
        parts.append(
            f"iPhone: picked apps reached a usage total {_plural(totals.phone_thresholds, 'time')} "
            f"(highest {format_duration(totals.phone_max_used_seconds)} in a session); "
            f"{_plural(totals.phone_nudges, 'reminder')} shown."
        )
    return "Phone companion: " + " ".join(parts)


def _describe_span(report: Report) -> str:
    t = report.totals
    span = report.span
    if span.first is None:
        dates = "All saved sessions"
    elif span.first == span.last:
        dates = _long_date(span.last)
    else:
        dates = f"{_long_date(span.first)} to {_long_date(span.last)}"
    if report.empty:
        return f"{dates}."
    parts = [_plural(t.sessions, "session")]
    if t.incomplete_sessions:
        parts.append(f"{t.incomplete_sessions} ended unexpectedly and count up to their last save")
    if t.time(Category.BREAK) > 0:
        parts.append(f"{format_duration(t.time(Category.BREAK))} of breaks")
    other = t.time(Category.EXCLUDED) + t.time(Category.UNOBSERVABLE)
    if other > 0:
        parts.append(f"{format_duration(other)} in other Anki windows or while Anki was busy")
    return f"{dates}. " + "; ".join(parts) + "."


def _describe_bucket(bucket: TrendBucket) -> str:
    return (
        f"{_bucket_name(bucket)}: {format_duration(bucket.focused_seconds)} estimated focus, "
        f"{format_duration(bucket.distracted_seconds)} detected distraction, "
        f"{_plural(bucket.incidents, 'incident')}."
    )


def _bucket_name(bucket: TrendBucket) -> str:
    if bucket.first == bucket.last:
        return _long_date(bucket.first)
    return f"Week of {_long_date(bucket.first)}"


def _short_date(day: date) -> str:
    return f"{day.day} {day.strftime('%b')}"


def _long_date(day: date) -> str:
    return f"{day.strftime('%a')} {day.day} {day.strftime('%b')} {day.year}"


def _seconds(value: float) -> str:
    return f"{round(value)} s"


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"
