"""Responsive layout of the settings window and the Focus Report at any text size.

Windows CI failed four times on layouts that fit macOS: each time a control was
as wide as its whole text (a combo box, a push button, a radio button, a
label that didn't wrap) or a row never stacked. These tests check every tab of
both windows, in every Qt style available offscreen, at text sizes up to the
widths Windows CI's fonts produced (see ``qt_layout.WINDOWS_CI_TEXT``), at the
minimum and the normal width, and while resizing back and forth. They assert
what a person would see (nothing cut off, squeezed or too short for its
text), never pixel sizes, which rightly differ per platform. A failure message
includes the layout tree that made the page too wide.

Needs Anki's ``aqt`` and PyQt6; skipped otherwise.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
qt = pytest.importorskip("aqt.qt", reason="needs Anki's aqt and PyQt6")

from anki_bully.integration import settings_dialog  # noqa: E402
from anki_bully.integration.report_window import ReportWindow  # noqa: E402
from anki_bully.integration.settings_dialog import SettingsWindow  # noqa: E402
from tests import qt_layout  # noqa: E402
from tests.test_report_qt import Source  # noqa: E402
from tests.test_settings_dialog_qt import Store, _hooks, _scroll_areas  # noqa: E402

SIZES = qt_layout.TEXT_SIZES
STYLES = qt_layout.offscreen_styles()
REPORT_STATES = ["data", "empty", "problem"]


@pytest.fixture(scope="module")
def app() -> Any:
    return qt.QApplication.instance() or qt.QApplication([])


@pytest.fixture
def store() -> Store:
    return Store(None)


@pytest.fixture
def text(app: Any, request: pytest.FixtureRequest) -> Iterator[float | str]:
    """Text at the size given by the ``size`` parameter (restored afterwards)."""
    size: float | str = request.param
    original = qt.QFont(app.font())
    app.setFont(qt_layout.sized_font(original, size))
    yield size
    app.setFont(original)


@pytest.fixture
def style(app: Any, request: pytest.FixtureRequest) -> Iterator[str]:
    previous = app.style().name()
    app.setStyle(request.param)
    yield request.param
    app.setStyle(previous)


def _settle(app: Any) -> None:
    app.processEvents()
    app.processEvents()  # rows rearrange, then the page settles


def _settings_tabs(app: Any, win: SettingsWindow) -> Iterator[tuple[int, Any]]:
    areas = _scroll_areas(win)  # in tab order
    for index in range(win._tabs.count()):
        win._tabs.setCurrentIndex(index)
        _settle(app)
        yield index, areas[index]


def _report(state: str) -> ReportWindow:
    source = Source()
    if state == "empty":
        source.rows, source.responses = [], []
        source.collecting = source.stored = False
    elif state == "problem":
        source.problem = "The saved focus data couldn't be read (StorageError)."
    return ReportWindow(None, source.hooks())


def _report_area(win: ReportWindow) -> Any:
    area = win.dialog.findChild(qt.QScrollArea)
    assert area is not None
    return area


def _page_fits(area: Any, where: object) -> None:
    problems = qt_layout.clipped(area)
    if problems:
        page = area.widget()
        tree = qt_layout.explain_minimum_width(page, area.viewport().width())
        pytest.fail(f"{where}: {problems}\n" + "\n".join(tree))


def _chrome_fits(window: Any, where: object) -> None:
    """Nothing around the pages is cut off or squeezed. Something too short for its
    wrapped text is only allowed once the window is as tall as the screen allows:
    the window asks for the height its text needs (``layout.FitChrome``)."""
    widths, heights = qt_layout.chrome_problems(window)
    assert widths == [], where
    if heights:
        assert window.minimumHeight() == qt_layout.screen_height_limit(window), (where, heights)


def _resize(app: Any, window: Any, width: int, height: int | None = None) -> None:
    window.resize(max(width, window.minimumWidth()), height or window.height())
    _settle(app)


def _widths(window: Any) -> list[int]:
    """The minimum width, the width it opens at, and a wide one."""
    return [window.minimumWidth(), settings_dialog.PREFERRED_SIZE[0], 1400]


# -- Every tab, every style, every text size ------------------------------------------------------


@pytest.mark.parametrize("style", STYLES, indirect=True)
@pytest.mark.parametrize("text", SIZES, indirect=True, ids=str)
def test_every_settings_tab_fits(app: Any, store: Store, style: str, text: float | str) -> None:
    win = SettingsWindow(None, _hooks(store))
    win.show()
    try:
        for width in _widths(win.dialog):
            _resize(app, win.dialog, width)
            for index, area in _settings_tabs(app, win):
                where = (style, text, width, index)
                _page_fits(area, where)
                _chrome_fits(win.dialog, where)
    finally:
        win.close()


@pytest.mark.parametrize("state", REPORT_STATES)
@pytest.mark.parametrize("style", STYLES, indirect=True)
@pytest.mark.parametrize("text", SIZES, indirect=True, ids=str)
def test_every_report_state_fits(app: Any, style: str, text: float | str, state: str) -> None:
    win = _report(state)
    win.show()
    _settle(app)
    try:
        for width in _widths(win.dialog):
            _resize(app, win.dialog, width)
            where = (style, text, width, state)
            _page_fits(_report_area(win), where)
            _chrome_fits(win.dialog, where)
            for tile in win._tiles:
                if tile.widget.isVisibleTo(win.dialog):
                    assert tile.widget.width() >= tile.widget.minimumSizeHint().width(), where
    finally:
        win.close()


@pytest.mark.parametrize("text", [1.0, 1.6, 2.4, 2.8, "windows-2.4x"], indirect=True, ids=str)
def test_settings_warning_banners_fit(app: Any, store: Store, text: float | str) -> None:
    """Both banners above the tabs at once (invalid stored settings, changed
    elsewhere): their text wraps and the window grows tall enough for it."""
    win = SettingsWindow(None, _hooks(store))
    win._load_banner.setVisible(True)
    win._external_banner.setVisible(True)
    win.show()
    try:
        for width in _widths(win.dialog):
            _resize(app, win.dialog, width)
            for index, area in _settings_tabs(app, win):
                _page_fits(area, (text, width, index))
                _chrome_fits(win.dialog, (text, width, index))
    finally:
        win.close()


@pytest.mark.parametrize("text", [1.0, 1.6, 2.8, "windows-2.8x"], indirect=True, ids=str)
def test_repeated_narrowing_and_widening(app: Any, store: Store, text: float | str) -> None:
    settings = SettingsWindow(None, _hooks(store))
    report = _report("data")
    try:
        for win in (settings, report):
            win.show()
            dialog = win.dialog
            minimum = dialog.minimumWidth()
            for width in (minimum, 1400, minimum + 40, 700, minimum, 520, 1400, minimum, 900):
                _resize(app, dialog, width)
                _chrome_fits(dialog, (text, width))
                if isinstance(win, SettingsWindow):
                    for index, area in _settings_tabs(app, win):
                        _page_fits(area, (text, width, index))
                else:
                    _page_fits(_report_area(win), (text, width))
        if text in (1.0, 1.6):
            # Back at a wide size, the compact layout returns: nothing stays stacked.
            _resize(app, settings.dialog, 1400, 900)
            for index, area in _settings_tabs(app, settings):
                stacked = [r for r in qt_layout.rearranged(area.widget()) if "stacked" in r]
                assert stacked == [], index
    finally:
        settings.close()
        report.close()


def test_ordinary_text_keeps_the_compact_layout_when_there_is_room(app: Any, store: Store) -> None:
    """With ordinary text and room to spare, nothing wraps or stacks and no button
    row is stacked: the compact layout. (At the default size, whether a row fits
    depends on the platform's fonts: Windows CI's are wide enough that a row
    rightly stacks there. The macOS appearance at the default size is checked by
    comparing renders; see docs/DEVELOPMENT.md.)"""
    win = SettingsWindow(None, _hooks(store))
    win.show()
    report = _report("data")
    report.show()
    try:
        for window in (win.dialog, report.dialog):
            _resize(app, window, 1400, 900)
        for index, area in _settings_tabs(app, win):
            assert qt_layout.rearranged(area.widget()) == [], index
            assert qt_layout.wrapped_controls(area.widget()) == [], index
        for window in (win.dialog, report.dialog):
            box = window.findChild(qt.QDialogButtonBox)
            assert box is not None
            assert box.orientation() == qt.Qt.Orientation.Horizontal
            assert window.minimumHeight() <= qt_layout.screen_height_limit(window)
    finally:
        win.close()
        report.close()


# -- The rules that make this work ----------------------------------------------------------------


def _windows(store: Store) -> list[Any]:
    return [SettingsWindow(None, _hooks(store)), _report("data"), _report("empty")]


def test_pages_use_controls_that_wrap(app: Any, store: Store) -> None:
    """A plain push button, combo box, radio button or check box is as wide as its
    whole text, and a label that doesn't wrap is as wide as its whole line: with
    large text, any one of them makes the page wider than the window. (The report's
    big tile values, like "15m 00s", are kept on one line on purpose: they set the
    tile's minimum width and the tiles reflow into fewer columns instead.)"""
    plain = (qt.QPushButton, qt.QComboBox, qt.QRadioButton, qt.QCheckBox)
    for win in _windows(store):
        win.show()
        try:
            allowed = {id(tile.value) for tile in getattr(win, "_tiles", [])}
            for area in win.dialog.findChildren(qt.QScrollArea):
                page = area.widget()
                for widget in qt_layout.laid_out(page, hidden=True):
                    name = qt_layout._label(widget)
                    assert type(widget) not in plain, name
                    if (
                        isinstance(widget, qt.QLabel)
                        and type(widget) is qt.QLabel
                        and not widget.wordWrap()
                        and " " in widget.text().strip()
                        and id(widget) not in allowed
                    ):
                        pytest.fail(f"{name} doesn't wrap")
        finally:
            win.close()


# -- The controls themselves -----------------------------------------------------------------------


def _check_wrapping_control(app: Any, control: Any, text: str) -> None:
    """Native at its natural width; at its minimum, only the longest word must fit,
    and the text wraps onto more lines instead of being cut off."""
    natural = control.sizeHint()
    control.resize(natural)
    control.show()
    app.processEvents()
    assert not control.wrapped, "drawn like an ordinary control at its natural width"
    assert control.heightForWidth(natural.width()) == natural.height()
    narrow = control.minimumSizeHint().width()
    metrics = qt.QFontMetrics(control.font())
    longest = max(metrics.horizontalAdvance(w) for w in text.replace("&", "").split())
    assert longest < narrow < natural.width(), "only the longest word must fit"
    control.resize(narrow, control.heightForWidth(narrow))
    app.processEvents()
    assert control.wrapped
    assert control.height() > natural.height(), "taller: the text wrapped"
    control.grab()  # paints the wrapped form
    control.setEnabled(False)
    control.grab()
    control.setEnabled(True)


def test_wrap_combo_box(app: Any) -> None:
    from anki_bully.integration.layout import WrapComboBox

    combo = WrapComboBox()
    items = ["Natural voice (AI-generated)", "System voice"]
    combo.addItems(items)
    _check_wrapping_control(app, combo, items[0])
    combo.setCurrentIndex(1)
    assert combo.currentText() == "System voice", "the text itself is never changed"
    assert combo.heightForWidth(combo.width()) <= combo.height()
    combo.close()
    combo.deleteLater()


def test_wrap_push_button(app: Any) -> None:
    from anki_bully.integration.layout import WrapPushButton

    button = WrapPushButton("Reset learned &timings…")
    clicks: list[bool] = []
    button.clicked.connect(clicks.append)
    _check_wrapping_control(app, button, button.text())
    button.click()
    assert clicks == [False]
    assert button.text() == "Reset learned &timings…"
    button.close()
    button.deleteLater()


def test_wrap_radio_button(app: Any) -> None:
    from anki_bully.integration.layout import WrapRadioButton

    group = qt.QWidget()
    first = WrapRadioButton("Ruthless (profanity, by explicit choice)")
    second = WrapRadioButton("Friendly")
    for button in (first, second):
        button.setParent(group)  # exclusive among siblings, like the personality choice
    _check_wrapping_control(app, first, first.text())
    assert first.hitButton(qt.QPoint(first.width() - 2, first.height() - 2)), "whole label"
    first.click()
    assert first.isChecked()
    second.click()
    assert second.isChecked()
    assert not first.isChecked(), "still exclusive"
    group.deleteLater()


def test_button_rows_stack_when_they_do_not_fit(app: Any) -> None:
    """Windows-sized text squeezed the report's Export CSV, Settings and Close row
    to 698 px when it needed 736: a button box now stacks its buttons instead, and
    the window asks for the height that needs. Stable: no flipping back and forth."""
    from anki_bully.integration.layout import FitChrome

    dialog = qt.QDialog()
    column = qt.QVBoxLayout(dialog)
    note = qt.QLabel("A warning that wraps onto several lines when the window is narrow. " * 3)
    note.setWordWrap(True)
    column.addWidget(note)
    box = qt.QDialogButtonBox(
        qt.QDialogButtonBox.StandardButton.Save
        | qt.QDialogButtonBox.StandardButton.Cancel
        | qt.QDialogButtonBox.StandardButton.RestoreDefaults
    )
    column.addWidget(box)
    FitChrome(dialog, 50)
    dialog.show()
    try:
        row = box.minimumSizeHint().width()
        margins = column.contentsMargins()
        chrome = margins.left() + margins.right()
        dialog.resize(row + chrome + 40, 400)
        _settle(app)
        assert box.orientation() == qt.Qt.Orientation.Horizontal
        dialog.setMinimumSize(100, 50)  # as the add-on's windows set theirs
        dialog.resize(row + chrome - 20, 400)
        _settle(app)
        assert box.orientation() == qt.Qt.Orientation.Vertical
        for _ in range(3):  # the same width keeps the same arrangement
            dialog.resize(dialog.width(), dialog.height())
            _settle(app)
            assert box.orientation() == qt.Qt.Orientation.Vertical
        for button in box.buttons():
            assert button.width() >= qt.QWidgetItem(button).minimumSize().width()
        dialog.resize(row + chrome + 200, 400)
        _settle(app)
        assert box.orientation() == qt.Qt.Orientation.Horizontal, "a row again with room"
        # Narrow: the window is tall enough for the wrapped note and the stacked buttons.
        dialog.resize(160, 50)
        _settle(app)
        assert note.height() >= note.heightForWidth(note.width())
        assert dialog.minimumHeight() > 50
    finally:
        dialog.close()
        dialog.deleteLater()


def test_reflow_fit_modes(app: Any) -> None:
    """``fit="minimum"`` keeps a row side by side while its cells' minimum widths fit
    (a slider can shrink); ``fit="natural"`` stacks as soon as their natural widths
    don't."""
    from anki_bully.integration.layout import Reflow

    def make(fit: str) -> tuple[Any, list[Any]]:
        label = qt.QLabel("Volume:")
        slider = qt.QSlider(qt.Qt.Orientation.Horizontal)
        value = qt.QLabel("100%")
        cells = [label, slider, value]
        return Reflow(cells, stretch=(0, 1, 0), fit=fit, vertical="fill"), cells

    rows = [make("minimum"), make("natural")]
    try:
        for row, _cells in rows:
            row.show()
        minimal, cells = rows[0]
        natural = sum(qt.QWidgetItem(c).sizeHint().width() for c in cells)
        least = sum(qt.QWidgetItem(c).minimumSize().width() for c in cells)
        assert least < natural
        width = (least + natural) // 2 + 2 * minimal._grid.horizontalSpacing()
        for row, _cells in rows:
            row.resize(width, 200)
        _settle(app)
        assert not rows[0][0].stacked, "minimum widths fit: side by side"
        assert rows[1][0].stacked, "natural widths don't: stacked"
        assert minimal.sizeHint().width() >= natural, "its size hint is the row, not the stack"
        with pytest.raises(ValueError, match="middle"):
            Reflow([qt.QLabel("x")], vertical="middle")
    finally:
        for row, _cells in rows:
            row.close()
            row.deleteLater()
