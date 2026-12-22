"""Layout helpers shared by the settings window and the Focus Report.

The Phase 4.1 lessons in one place: windows start at a size that fits the
screen, hierarchy comes from fonts derived from the window's own font (never
colors), descriptions are short with details in tooltips that screen readers
also get, and scrolling pages show a "More below" button while content is
clipped. Only imported inside Anki (and by Qt tests).
"""

from __future__ import annotations

import weakref
from collections.abc import Callable, Sequence
from typing import Any

from aqt.qt import (
    QCheckBox,
    QFont,
    QFontMetrics,
    QGridLayout,
    QLabel,
    QLayout,
    QLayoutItem,
    QObject,
    QPaintEvent,
    QPalette,
    QPoint,
    QRect,
    QResizeEvent,
    QScrollArea,
    QSize,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QStyleOptionFocusRect,
    QStylePainter,
    Qt,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

SCREEN_FRACTION = (0.9, 0.85)
"""Never start larger than this share of the screen's available area."""
SPACING = 6
"""Between controls within a section."""
SECTION_GAP = 14
"""Before each section heading."""
PAGE_MARGINS = (12, 10, 12, 8)
NOTE_SCALE = 0.92
"""Descriptions are this much smaller than the window font (never a color change)."""
MORE_BELOW_TEXT = "More below ↓"


def fit_size(
    preferred: tuple[int, int], minimum: tuple[int, int], available: tuple[int, int]
) -> tuple[tuple[int, int], tuple[int, int]]:
    """Start size and minimum size that fit the screen's available area."""
    max_w = int(available[0] * SCREEN_FRACTION[0])
    max_h = int(available[1] * SCREEN_FRACTION[1])
    min_w, min_h = min(minimum[0], max_w), min(minimum[1], max_h)
    return (
        (max(min_w, min(preferred[0], max_w)), max(min_h, min(preferred[1], max_h))),
        (min_w, min_h),
    )


def apply_size(window: QWidget, preferred: tuple[int, int], minimum: tuple[int, int]) -> None:
    screen = window.screen()
    if screen is None:
        size, smallest = preferred, minimum
    else:
        area = screen.availableGeometry()
        size, smallest = fit_size(preferred, minimum, (area.width(), area.height()))
    window.setMinimumSize(*smallest)
    window.resize(*size)


def fit_minimum_width(window: QWidget, areas: Sequence[QScrollArea], minimum_width: int) -> int:
    """Raise ``window``'s minimum width to what its scrolling pages need.

    The pages never scroll sideways, so a window narrower than its widest
    page's minimum would clip controls out of reach. That minimum depends on
    the platform's fonts and style: Windows and larger system text need more
    than macOS at its defaults. So the minimum is measured, never below
    ``minimum_width`` and never wider than the screen allows. Call it once the
    window is shown (its layout has run). Returns the minimum width applied.
    """
    layout = window.layout()
    if layout is not None:
        layout.activate()
    shown = [area for area in areas if area.isVisible()] or list(areas)
    if not shown:
        return minimum_width
    # Everything around the scroll area, measured on its full width (whether or not
    # its scroll bar happens to be showing); then room for a scroll bar is reserved,
    # since any page may need one.
    area = shown[0]
    chrome: int = window.width() - area.width()
    style = window.style()
    scrollbar: int = style.pixelMetric(QStyle.PixelMetric.PM_ScrollBarExtent) if style else 16
    bar = area.verticalScrollBar()
    if bar is not None:
        scrollbar = max(scrollbar, bar.sizeHint().width())
    widest: int = 0
    for area in areas:
        page = area.widget()
        if page is not None:
            page.ensurePolished()
            widest = max(widest, page.minimumSizeHint().width())
    needed: int = max(minimum_width, widest + chrome + scrollbar)
    if layout is not None:
        # The controls around the pages (tab bar, buttons) must fit too.
        needed = max(needed, layout.totalMinimumSize().width())
    screen = window.screen()
    if screen is not None:
        needed = min(needed, int(screen.availableGeometry().width() * SCREEN_FRACTION[0]))
    window.setMinimumWidth(needed)
    if window.width() < needed:
        window.resize(needed, window.height())
    return needed


class WrapCheckBox(QCheckBox):  # type: ignore[misc, unused-ignore]
    """A check box whose label wraps when there isn't room for it on one line.

    At its natural width it is an ordinary, natively drawn check box. Narrower
    (a small window, large text, a wordy platform style), it draws the
    indicator and a word-wrapped label itself instead of being cut off, so it
    never forces the window wider than its longest word. The text, mnemonic,
    accessible name and signals are the check box's own throughout.
    """

    _FLAGS = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap

    def __init__(self, text: str) -> None:
        super().__init__(text)
        # Like a word-wrapped QLabel: its height follows its width.
        policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        policy.setHeightForWidth(True)
        self.setSizePolicy(policy)

    def _option(self) -> QStyleOptionButton:
        option = QStyleOptionButton()
        self.initStyleOption(option)
        return option

    def _label_left(self) -> int:
        """Where the label starts: after the indicator and the style's spacing."""
        style = self.style()
        option = self._option()
        option.rect = QRect(0, 0, max(self.width(), super().sizeHint().width()), 1)
        if style is None:
            return 20
        indicator = style.subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
        spacing = style.pixelMetric(QStyle.PixelMetric.PM_CheckBoxLabelSpacing, option, self)
        left: int = indicator.right() + 1 + spacing
        return left

    @property
    def wrapped(self) -> bool:
        """Too narrow for one line, so the label is drawn wrapped."""
        return bool(self.width() < super().sizeHint().width())

    def _native(self) -> bool:
        """Drawn by the style as usual: one line, at its usual height."""
        return not self.wrapped and self.height() <= super().sizeHint().height()

    def _text_height(self, width: int) -> int:
        metrics = QFontMetrics(self.font())
        flags = int(self._FLAGS.value) | int(Qt.TextFlag.TextShowMnemonic.value)
        bounds = metrics.boundingRect(QRect(0, 0, max(1, width), 100_000), flags, self.text())
        height: int = bounds.height()
        return height

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt API name)
        metrics = QFontMetrics(self.font())
        words = self.text().replace("&&", "\0").replace("&", "").replace("\0", "&").split()
        longest = max((metrics.horizontalAdvance(word) for word in words), default=0)
        natural = super().sizeHint()
        return QSize(min(natural.width(), self._label_left() + longest + 2), natural.height())

    def hasHeightForWidth(self) -> bool:  # noqa: N802 (Qt API name)
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802 (Qt API name)
        natural = super().sizeHint()
        if width >= natural.width():
            height: int = natural.height()
            return height
        padding = max(0, natural.height() - QFontMetrics(self.font()).height())
        wrapped: int = max(
            natural.height(), self._text_height(width - self._label_left()) + padding
        )
        return wrapped

    def hitButton(self, pos: QPoint) -> bool:  # noqa: N802 (Qt API name)
        if self.wrapped:
            return bool(self.rect().contains(pos))
        return bool(super().hitButton(pos))

    def paintEvent(self, event: QPaintEvent | None) -> None:  # noqa: N802 (Qt API name)
        style = self.style()
        if self._native() or style is None:
            super().paintEvent(event)
            return
        painter = QStylePainter(self)
        option = self._option()
        natural = super().sizeHint().height()
        indicator = style.subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, option, self)
        indicator.moveTop(max(0, (natural - indicator.height()) // 2))  # beside the first line
        option.rect = indicator
        painter.drawPrimitive(QStyle.PrimitiveElement.PE_IndicatorCheckBox, option)
        top = max(0, (natural - QFontMetrics(self.font()).height()) // 2)
        left = self._label_left()
        text = QRect(left, top, max(1, self.width() - left), max(1, self.height() - top))
        flags = int(self._FLAGS.value)
        if style.styleHint(QStyle.StyleHint.SH_UnderlineShortcut, option, self):
            flags |= int(Qt.TextFlag.TextShowMnemonic.value)
        else:
            flags |= int(Qt.TextFlag.TextHideMnemonic.value)
        painter.drawItemText(
            text,
            flags,
            option.palette,
            self.isEnabled(),
            self.text(),
            QPalette.ColorRole.WindowText,
        )
        if self.hasFocus():
            focus = QStyleOptionFocusRect()
            focus.initFrom(self)
            focus.rect = QFontMetrics(self.font()).boundingRect(text, flags, self.text())
            painter.drawPrimitive(QStyle.PrimitiveElement.PE_FrameFocusRect, focus)


class Reflow(QWidget):  # type: ignore[misc, unused-ignore]
    """Widgets side by side, ``columns`` per row, while they fit at their natural
    widths; otherwise stacked in a single column.

    Its minimum width is the stacked one, so a small window or large text
    never cuts a row off: the row stacks instead. Cells whose ``stretch`` is 0
    keep their natural width (left-aligned); others take the spare width.
    An indent set with ``setContentsMargins`` counts toward both widths.
    """

    def __init__(
        self,
        cells: Sequence[QWidget],
        *,
        columns: int | None = None,
        stretch: Sequence[int] = (),
        spacing: int = SPACING,
    ) -> None:
        super().__init__()
        self._cells = list(cells)
        self._columns = max(1, columns or len(self._cells))
        self._stretch = [*stretch, *([0] * self._columns)][: self._columns]
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(spacing)
        self._grid.setVerticalSpacing(SPACING)
        # The minimum is ours (the stacked one), not the current arrangement's.
        self._grid.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self._current = 0
        self._arrange(self._columns)

    @property
    def stacked(self) -> bool:
        return self._current == 1 and self._columns > 1

    def _arrange(self, columns: int) -> None:
        if columns == self._current:
            return
        for cell in self._cells:
            self._grid.removeWidget(cell)
        for column in range(self._columns + 1):
            self._grid.setColumnStretch(column, 0)
        for index, cell in enumerate(self._cells):
            column = index % columns
            fill = self._stretch[index % self._columns] > 0
            # Vertically centred in the row (a check box beside a taller spin box).
            align = Qt.AlignmentFlag.AlignVCenter
            if not fill:
                align |= Qt.AlignmentFlag.AlignLeft
            self._grid.addWidget(cell, index // columns, column, align)
        if columns > 1:
            for column, factor in enumerate(self._stretch):
                self._grid.setColumnStretch(column, factor)
            if not any(self._stretch):
                # Keep the cells together on the left: an empty last column takes the
                # spare width.
                self._grid.setColumnStretch(columns, 1)
        self._current = columns
        self._grid.invalidate()
        self.updateGeometry()

    def _side_by_side_width(self) -> int:
        widths = [0] * self._columns
        for index, cell in enumerate(self._cells):
            if not cell.isHidden():
                column = index % self._columns
                widths[column] = max(widths[column], cell.sizeHint().width())
        used = [width for width in widths if width > 0]
        spacing = max(0, self._grid.horizontalSpacing())
        total: int = sum(used) + spacing * max(0, len(used) - 1) + self._margin_width()
        return total

    def _margin_width(self) -> int:
        """Left and right margins: the grid's and the widget's own (an indent set
        with ``setContentsMargins``, which Qt keeps outside the layout)."""
        grid = self._grid.contentsMargins()
        own = self.contentsMargins()
        width: int = grid.left() + grid.right() + own.left() + own.right()
        return width

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt API name)
        widest: int = 0
        for index in range(self._grid.count()):
            item = self._grid.itemAt(index)
            if item is not None and item.widget() is not None and not item.isEmpty():
                widest = max(widest, item.minimumSize().width())  # policy-aware, like Qt's
        own = self.contentsMargins()
        width: int = widest + self._margin_width()
        return QSize(width, self._grid.minimumSize().height() + own.top() + own.bottom())

    def resizeEvent(self, event: QResizeEvent | None) -> None:  # noqa: N802 (Qt API name)
        if event is not None:
            fits = event.size().width() >= self._side_by_side_width()
            self._arrange(self._columns if fits else 1)
        super().resizeEvent(event)


def release_when_destroyed(window: object, dialog: QWidget) -> None:
    """Once Qt destroys ``dialog``, make ``window`` drop every Qt object it holds.

    PyQt can't tell when Qt deletes an object that Qt itself created (a button
    box's standard buttons, a scroll area's scroll bars and viewport). Its
    Python wrapper stays "alive" for as long as anything references it, even
    indirectly through a kept wrapper of its parent, and PyQt may later hand
    that stale wrapper back for a different object that Qt creates at the same
    address. Calling methods on it then corrupts memory (Linux CI crashed in
    ``QPushButton.setAutoDefault`` on what was really a ``QTabBar``).

    A window object can outlive its dialog: Qt deletes a closed dialog later,
    and Python frees the window object whenever its garbage collector runs. So
    the window forgets its widgets as soon as the dialog is destroyed. (A
    window already being freed by Python is left alone: the weak reference is
    gone by then.)
    """
    ref = weakref.ref(window)

    def forget(_destroyed: object = None) -> None:
        owner = ref()
        if owner is not None:
            _forget_qt_objects(owner)

    dialog.destroyed.connect(forget)


def _holds_qt(value: Any, depth: int = 0) -> bool:
    if isinstance(value, (QObject, QLayoutItem)):
        return True
    if depth >= 3:
        return False
    if isinstance(value, dict):
        return any(_holds_qt(item, depth + 1) for item in value.values())
    if isinstance(value, (list, tuple, set, frozenset)):
        return any(_holds_qt(item, depth + 1) for item in value)
    attributes = getattr(value, "__dict__", None)
    if isinstance(attributes, dict) and not isinstance(value, type):
        return any(_holds_qt(item, depth + 1) for item in attributes.values())
    return False


def _forget_qt_objects(owner: object) -> None:
    for name, value in list(vars(owner).items()):
        if _holds_qt(value):
            setattr(owner, name, None)


def heading_font(widget: QWidget, scale: float = 1.0) -> QFont:
    font = QFont(widget.font())
    font.setBold(True)
    if scale != 1.0 and font.pointSizeF() > 0:
        font.setPointSizeF(font.pointSizeF() * scale)
    return font


def note_font(widget: QWidget) -> QFont:
    font = QFont(widget.font())
    if font.pointSizeF() > 0:
        font.setPointSizeF(font.pointSizeF() * NOTE_SCALE)
    return font


def set_tip(widget: QWidget, text: str) -> None:
    """Hover help that screen readers also get."""
    widget.setToolTip(text)
    widget.setAccessibleDescription(text)


def page() -> tuple[QWidget, QVBoxLayout]:
    widget = QWidget()
    layout = QVBoxLayout(widget)
    layout.setContentsMargins(*PAGE_MARGINS)
    layout.setSpacing(SPACING)
    return widget, layout


def section(
    layout: QVBoxLayout, title: str, font: QFont, *, first: bool = False, stretch: int = 0
) -> QVBoxLayout:
    """A bold heading followed by the section's controls (no group-box padding)."""
    if not first:
        layout.addSpacing(SECTION_GAP - SPACING)
    heading = QLabel(title)
    heading.setFont(font)
    heading.setAccessibleName(f"{title} section")
    layout.addWidget(heading)
    body = QVBoxLayout()
    body.setSpacing(SPACING)
    layout.addLayout(body, stretch)
    return body


class _ScrollArea(QScrollArea):  # type: ignore[misc, unused-ignore]
    """A scroll area with a "More below" button, that also reports the width about to
    become available *before* it sizes its page, so the page can adapt first (and
    is then sized once, correctly).

    The button's callbacks are this object's own methods, connected directly:
    PyQt drops such connections when the object is destroyed. Closures (lambdas)
    would instead keep the area, and the scroll bar wrappers PyQt attaches to it,
    alive after Qt deletes them; see :func:`release_when_destroyed`.
    """

    def __init__(self, on_resize: Callable[[int], None] | None, more: QToolButton) -> None:
        super().__init__()
        self._on_resize = on_resize
        self._more = more

    def resizeEvent(self, event: QResizeEvent | None) -> None:  # noqa: N802 (Qt API name)
        # By now Qt has already laid out the viewport at its new size; the page
        # is fitted to it in super().resizeEvent().
        viewport = self.viewport()
        if self._on_resize is not None and viewport is not None:
            self._on_resize(viewport.width())
        super().resizeEvent(event)

    def update_more(self, *_args: object) -> None:
        bar = self.verticalScrollBar()
        if bar is not None:
            self._more.setVisible(bar.maximum() > 0 and bar.value() < bar.maximum())

    def page_down(self, *_args: object) -> None:
        bar = self.verticalScrollBar()
        if bar is not None:
            bar.setValue(bar.value() + bar.pageStep())


def scroll_with_more(
    content: QWidget, font: QFont, tip: str, on_resize: Callable[[int], None] | None = None
) -> tuple[QWidget, QToolButton]:
    """A vertically scrolling page with a "More below" button while content is clipped.

    ``on_resize(width)`` is called whenever the visible area changes size, with
    its new width, before the page is fitted to it (the page itself can't get
    narrower than its own minimum, so its size isn't a usable signal).
    """
    more = QToolButton()
    more.setText(MORE_BELOW_TEXT)
    more.setAutoRaise(True)
    more.setFont(font)
    more.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    set_tip(more, tip)
    area = _ScrollArea(on_resize, more)
    area.setWidgetResizable(True)
    area.setFrameShape(QScrollArea.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(content)
    container = QWidget()
    column = QVBoxLayout(container)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(0)
    column.addWidget(area, 1)
    column.addWidget(more, 0, Qt.AlignmentFlag.AlignHCenter)
    bar = area.verticalScrollBar()
    if bar is not None:
        bar.rangeChanged.connect(area.update_more)
        bar.valueChanged.connect(area.update_more)
    more.clicked.connect(area.page_down)
    area.update_more()
    return container, more


def escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
