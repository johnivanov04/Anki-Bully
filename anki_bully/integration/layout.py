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
from typing import TYPE_CHECKING, Any

from aqt.qt import (
    QAbstractButton,
    QCheckBox,
    QComboBox,
    QDialogButtonBox,
    QEvent,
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
    QPushButton,
    QRadioButton,
    QRect,
    QResizeEvent,
    QScrollArea,
    QSize,
    QSizePolicy,
    QStyle,
    QStyleOptionButton,
    QStyleOptionComboBox,
    QStyleOptionFocusRect,
    QStylePainter,
    Qt,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetItem,
)

if TYPE_CHECKING:
    _ButtonBase = QAbstractButton
else:
    _ButtonBase = object  # a mixin: the Qt class comes second in each subclass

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


def _plain(text: str) -> str:
    """``text`` without mnemonic markers (``&&`` stays a literal ``&``)."""
    return text.replace("&&", "\0").replace("&", "").replace("\0", "&")


def _longest_word(metrics: QFontMetrics, texts: Sequence[str]) -> int:
    """Width of the widest word in ``texts``: the narrowest they can wrap to."""
    words = [word for text in texts for word in _plain(text).split()]
    widest: int = max((metrics.horizontalAdvance(word) for word in words), default=0)
    return widest


def _wrapped_height(metrics: QFontMetrics, width: int, texts: Sequence[str]) -> int:
    """Height of the tallest of ``texts`` word-wrapped to ``width``."""
    flags = int(Qt.TextFlag.TextWordWrap.value) | int(Qt.TextFlag.TextShowMnemonic.value)
    tallest: int = max(
        (
            metrics.boundingRect(QRect(0, 0, max(1, width), 100_000), flags, text).height()
            for text in texts
        ),
        default=metrics.height(),
    )
    return tallest


def _mnemonic_flag(style: QStyle, option: Any, widget: QWidget) -> int:
    shown = style.styleHint(QStyle.StyleHint.SH_UnderlineShortcut, option, widget)
    flag = Qt.TextFlag.TextShowMnemonic if shown else Qt.TextFlag.TextHideMnemonic
    return int(flag.value)


def _wrapping_policy() -> QSizePolicy:
    """Shrinkable below the natural width (a push button's and a combo box's default
    policies aren't) and free to grow taller as the text wraps (their fixed height
    would cut it off). Layouts still give them their natural size when there is
    room, so they look the same as before."""
    policy = QSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
    policy.setHeightForWidth(True)
    return policy


class _WrapIndicator(_ButtonBase):  # type: ignore[misc, valid-type, unused-ignore]
    """A check box or radio button whose label wraps when there isn't room for it
    on one line.

    At its natural width it is an ordinary, natively drawn control. Narrower (a
    small window, large text, a wordy platform style), it draws the indicator
    and a word-wrapped label itself instead of being cut off, so it never forces
    the window wider than its longest word. The text, mnemonic, accessible name
    and signals are the control's own throughout.
    """

    _FLAGS = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap
    _INDICATOR: QStyle.SubElement
    _LABEL_SPACING: QStyle.PixelMetric
    _PRIMITIVE: QStyle.PrimitiveElement

    if TYPE_CHECKING:  # provided by QCheckBox and QRadioButton

        def initStyleOption(self, option: QStyleOptionButton | None) -> None: ...  # noqa: N802

    def _wrap_policy(self) -> None:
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
        indicator = style.subElementRect(self._INDICATOR, option, self)
        spacing = style.pixelMetric(self._LABEL_SPACING, option, self)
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
        longest = _longest_word(QFontMetrics(self.font()), [self.text()])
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
        indicator = style.subElementRect(self._INDICATOR, option, self)
        indicator.moveTop(max(0, (natural - indicator.height()) // 2))  # beside the first line
        option.rect = indicator
        painter.drawPrimitive(self._PRIMITIVE, option)
        top = max(0, (natural - QFontMetrics(self.font()).height()) // 2)
        left = self._label_left()
        text = QRect(left, top, max(1, self.width() - left), max(1, self.height() - top))
        flags = int(self._FLAGS.value) | _mnemonic_flag(style, option, self)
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


class WrapCheckBox(_WrapIndicator, QCheckBox):  # type: ignore[misc, unused-ignore]
    """A check box whose label wraps when there isn't room for it on one line."""

    _INDICATOR = QStyle.SubElement.SE_CheckBoxIndicator
    _LABEL_SPACING = QStyle.PixelMetric.PM_CheckBoxLabelSpacing
    _PRIMITIVE = QStyle.PrimitiveElement.PE_IndicatorCheckBox

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self._wrap_policy()


class WrapRadioButton(_WrapIndicator, QRadioButton):  # type: ignore[misc, unused-ignore]
    """A radio button whose label wraps when there isn't room for it on one line."""

    _INDICATOR = QStyle.SubElement.SE_RadioButtonIndicator
    _LABEL_SPACING = QStyle.PixelMetric.PM_RadioButtonLabelSpacing
    _PRIMITIVE = QStyle.PrimitiveElement.PE_IndicatorRadioButton

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self._wrap_policy()


class WrapPushButton(QPushButton):  # type: ignore[misc, unused-ignore]
    """A push button whose label wraps when there isn't room for it on one line.

    Like :class:`WrapCheckBox`: at its natural width it's an ordinary, natively
    drawn button. Narrower, it draws the style's button with the label
    word-wrapped inside (taller), so it never forces a window wider than its
    longest word. Text, mnemonic, accessible name and signals are unchanged.
    """

    def __init__(self, text: str) -> None:
        super().__init__(text)
        # Enter belongs to the dialog's default button (Save), never to whichever
        # page button has focus. Set here, not by searching the dialog afterwards.
        self.setAutoDefault(False)
        self.setSizePolicy(_wrapping_policy())

    def _padding(self) -> int:
        """Everything but the label: the style's margins (and, for short labels, its
        minimum button width, which then never needs to wrap)."""
        advance = QFontMetrics(self.font()).horizontalAdvance(_plain(self.text()))
        padding: int = max(0, super().sizeHint().width() - advance)
        return padding

    @property
    def wrapped(self) -> bool:
        return bool(self.width() < super().sizeHint().width())

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt API name)
        natural = super().sizeHint()
        longest = _longest_word(QFontMetrics(self.font()), [self.text()])
        return QSize(min(natural.width(), self._padding() + longest), natural.height())

    def hasHeightForWidth(self) -> bool:  # noqa: N802 (Qt API name)
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802 (Qt API name)
        natural = super().sizeHint()
        if width >= natural.width():
            height: int = natural.height()
            return height
        metrics = QFontMetrics(self.font())
        extra = max(0, natural.height() - metrics.height())
        text = _wrapped_height(metrics, width - self._padding(), [self.text()])
        wrapped: int = max(natural.height(), text + extra)
        return wrapped

    def paintEvent(self, event: QPaintEvent | None) -> None:  # noqa: N802 (Qt API name)
        style = self.style()
        if not self.wrapped or style is None:
            super().paintEvent(event)
            return
        painter = QStylePainter(self)
        option = QStyleOptionButton()
        self.initStyleOption(option)
        text = option.text
        option.text = ""
        painter.drawControl(QStyle.ControlElement.CE_PushButton, option)  # bevel and focus
        option.text = text
        contents = style.subElementRect(QStyle.SubElement.SE_PushButtonContents, option, self)
        flags = (
            int(Qt.AlignmentFlag.AlignCenter.value)
            | int(Qt.TextFlag.TextWordWrap.value)
            | _mnemonic_flag(style, option, self)
        )
        painter.drawItemText(
            contents,
            flags,
            option.palette,
            self.isEnabled(),
            text,
            QPalette.ColorRole.ButtonText,
        )


class WrapComboBox(QComboBox):  # type: ignore[misc, unused-ignore]
    """A drop-down list whose shown choice wraps when there isn't room for it.

    A combo box is normally as wide as its longest choice, which large text can
    make wider than the screen. At its natural width this is an ordinary,
    natively drawn combo box. Narrower, it draws the style's frame and arrow with
    the current choice word-wrapped (taller), so it never forces a window wider
    than the longest word of any choice. The list that opens shows every choice
    in full, as usual. Items, signals and accessibility are the combo box's own.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setSizePolicy(_wrapping_policy())
        self.currentIndexChanged.connect(self.update)

    def _texts(self) -> list[str]:
        return [self.itemText(index) for index in range(self.count())]

    def _padding(self) -> int:
        """Frame, arrow and margins: the natural width less the longest choice."""
        metrics = QFontMetrics(self.font())
        widest = max((metrics.horizontalAdvance(text) for text in self._texts()), default=0)
        padding: int = max(0, super().sizeHint().width() - widest)
        return padding

    @property
    def wrapped(self) -> bool:
        """Too narrow for the current choice on one line."""
        advance = QFontMetrics(self.font()).horizontalAdvance(self.currentText())
        return bool(self.width() < self._padding() + advance)

    def minimumSizeHint(self) -> QSize:  # noqa: N802 (Qt API name)
        natural = super().sizeHint()
        longest = _longest_word(QFontMetrics(self.font()), self._texts())
        return QSize(min(natural.width(), self._padding() + longest), natural.height())

    def hasHeightForWidth(self) -> bool:  # noqa: N802 (Qt API name)
        return True

    def heightForWidth(self, width: int) -> int:  # noqa: N802 (Qt API name)
        natural = super().sizeHint()
        if width >= natural.width():
            height: int = natural.height()
            return height
        metrics = QFontMetrics(self.font())
        extra = max(0, natural.height() - metrics.height())
        # The tallest choice, so the height doesn't jump when the choice changes.
        text = _wrapped_height(metrics, width - self._padding(), self._texts())
        wrapped: int = max(natural.height(), text + extra)
        return wrapped

    def paintEvent(self, event: QPaintEvent | None) -> None:  # noqa: N802 (Qt API name)
        style = self.style()
        if not self.wrapped or style is None:
            super().paintEvent(event)
            return
        painter = QStylePainter(self)
        painter.setPen(self.palette().color(QPalette.ColorRole.Text))
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        text = option.currentText
        option.currentText = ""
        painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
        painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)
        field = style.subControlRect(
            QStyle.ComplexControl.CC_ComboBox,
            option,
            QStyle.SubControl.SC_ComboBoxEditField,
            self,
        )
        flags = (
            int(Qt.AlignmentFlag.AlignLeft.value)
            | int(Qt.AlignmentFlag.AlignVCenter.value)
            | int(Qt.TextFlag.TextWordWrap.value)
        )
        painter.drawItemText(
            field.adjusted(1, 0, -1, 0),
            flags,
            option.palette,
            self.isEnabled(),
            text,
            QPalette.ColorRole.NoRole,  # the pen set above, as QComboBox does
        )


class Reflow(QWidget):  # type: ignore[misc, unused-ignore]
    """Widgets side by side, ``columns`` per row, while they fit at their natural
    widths; otherwise stacked in a single column.

    Its minimum width is the stacked one, so a small window or large text
    never cuts a row off: the row stacks instead. Cells whose ``stretch`` is 0
    keep their natural width (left-aligned); others take the spare width.
    An indent set with ``setContentsMargins`` counts toward both widths.

    ``fit="minimum"`` keeps cells side by side for as long as their *minimum*
    widths fit (wrapping text beside its neighbour, like a grid), rather than
    their natural widths. ``vertical`` places cells within a side-by-side row:
    ``"center"``, ``"top"``, or ``"fill"`` (the row's full height, like a box
    layout; a cell with a smaller maximum height is centred).
    """

    def __init__(
        self,
        cells: Sequence[QWidget],
        *,
        columns: int | None = None,
        stretch: Sequence[int] = (),
        spacing: int = SPACING,
        vertical_spacing: int = SPACING,
        fit: str = "natural",
        vertical: str = "center",
    ) -> None:
        super().__init__()
        if fit not in ("natural", "minimum") or vertical not in ("center", "top", "fill"):
            raise ValueError((fit, vertical))
        self._fit_minimum = fit == "minimum"
        self._vertical = vertical
        self._cells = list(cells)
        self._columns = max(1, columns or len(self._cells))
        self._stretch = [*stretch, *([0] * self._columns)][: self._columns]
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(spacing)
        self._grid.setVerticalSpacing(vertical_spacing)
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
            if self._vertical == "fill" and columns > 1:
                # No alignment: the cell takes its column's width and the row's height.
                self._grid.addWidget(cell, index // columns, column)
                continue
            # Vertically centred in the row (a check box beside a taller spin box).
            align = (
                Qt.AlignmentFlag.AlignTop
                if self._vertical == "top"
                else Qt.AlignmentFlag.AlignVCenter
            )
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

    def _column_widths(self) -> list[int]:
        """Per column, the width its cells need side by side: natural, or minimum."""
        widths = [0] * self._columns
        for index, cell in enumerate(self._cells):
            if not cell.isHidden():
                column = index % self._columns
                width = (
                    QWidgetItem(cell).minimumSize().width()
                    if self._fit_minimum
                    else cell.sizeHint().width()
                )
                widths[column] = max(widths[column], width)
        return widths

    def _side_by_side_width(self) -> int:
        used = [width for width in self._column_widths() if width > 0]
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

    def sizeHint(self) -> QSize:  # noqa: N802 (Qt API name)
        """Preferred: side by side at natural widths, whatever the current arrangement.
        (The stacked arrangement's own hint would be narrow, and a parent that went
        by it would never give the row room to go side by side again.)"""
        widths = [0] * self._columns
        for index, cell in enumerate(self._cells):
            if not cell.isHidden():
                column = index % self._columns
                # Never below an explicit minimum (equal-width spin boxes have one).
                natural = max(cell.sizeHint().width(), QWidgetItem(cell).minimumSize().width())
                widths[column] = max(widths[column], natural)
        used = [width for width in widths if width > 0]
        spacing = max(0, self._grid.horizontalSpacing())
        width: int = sum(used) + spacing * max(0, len(used) - 1) + self._margin_width()
        return QSize(width, super().sizeHint().height())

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
            self._pin_columns()
        super().resizeEvent(event)

    def _pin_columns(self) -> None:
        """Side by side at natural widths means *at* them. A stretching column would
        otherwise be shared out by its stretch factor alone, squeezing a shrinkable
        cell (a ``Wrap*`` control) into wrapping while the row fits. Columns without
        stretch already get their natural width. Stacked, or fitting by minimum,
        nothing is pinned."""
        pin = not self._fit_minimum and self._current > 1
        widths = [0] * self._columns
        if pin:
            for index, cell in enumerate(self._cells):
                column = index % self._columns
                if self._stretch[column] > 0 and not cell.isHidden():
                    # As the grid measures it (macOS styles add layout margins).
                    natural = QWidgetItem(cell).sizeHint().width()
                    widths[column] = max(widths[column], natural)
        for column, width in enumerate(widths):
            if self._grid.columnMinimumWidth(column) != width:
                self._grid.setColumnMinimumWidth(column, width)


class FitChrome(QObject):  # type: ignore[misc, unused-ignore]
    """Keep a window's fixed parts (banners, check box, buttons) usable at any size.

    The scrolling pages wrap and stack on their own, but the controls around
    them sit in the window's own layout, and Qt sizes a window by its layout's
    plain minimum size, which ignores how tall wrapped text gets at a given
    width. So, on every resize and layout change:

    * a button box whose buttons don't fit side by side stacks them
      vertically (and goes back to a row once they fit), and
    * the window's minimum height grows to what its wrapped text needs at the
      current width (never above the screen's available height, never below
      ``minimum_height``), so nothing is squeezed shorter than its text.

    At ordinary text sizes neither applies, so nothing changes. The filter is
    owned by the window and keeps no references to its widgets.
    """

    def __init__(self, window: QWidget, minimum_height: int) -> None:
        super().__init__(window)
        self._minimum_height = minimum_height
        self._busy = False
        window.installEventFilter(self)

    def eventFilter(self, watched: QObject | None, event: QEvent | None) -> bool:  # noqa: N802 (Qt API name)
        kind = event.type() if event is not None else None
        if (
            not self._busy
            and isinstance(watched, QWidget)
            and kind in (QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.LayoutRequest)
        ):
            self._busy = True
            try:
                self.fit(watched)
            finally:
                self._busy = False
        return False

    def fit(self, window: QWidget) -> None:
        layout = window.layout()
        if layout is None or not window.isVisible():
            return
        margins = layout.contentsMargins()
        width = window.width() - margins.left() - margins.right()
        for index in range(layout.count()):
            item = layout.itemAt(index)
            box = item.widget() if item is not None else None
            if isinstance(box, QDialogButtonBox) and not box.isHidden():
                _stack_buttons_to_fit(box, width)
        layout.activate()
        needed = layout.minimumSize().height()
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if item is None or item.isEmpty() or not item.hasHeightForWidth():
                continue
            needed += max(0, item.heightForWidth(width) - item.minimumSize().height())
        screen = window.screen()
        if screen is not None:
            needed = min(needed, int(screen.availableGeometry().height() * SCREEN_FRACTION[1]))
        needed = max(needed, self._minimum_height)
        if window.minimumHeight() != needed:
            window.setMinimumHeight(needed)


def _button_row_estimate(box: QDialogButtonBox) -> int:
    """At least the width ``box``'s buttons need side by side, measured while stacked.

    One gap per button also covers the stretch between the button groups, so
    this never underestimates Qt's own row (which would make the box flip
    back and forth); overestimating only keeps it stacked a little longer.
    """
    buttons = [button for button in box.buttons() if not button.isHidden()]
    style = box.style()
    gap: int = -1
    if style is not None:
        gap = style.combinedLayoutSpacing(
            QSizePolicy.ControlType.PushButton,
            QSizePolicy.ControlType.PushButton,
            Qt.Orientation.Horizontal,
        )
    margins = box.contentsMargins()
    buttons_width: int = sum(QWidgetItem(button).minimumSize().width() for button in buttons)
    total: int = buttons_width + max(gap, SPACING) * len(buttons) + margins.left() + margins.right()
    return total


def _stack_buttons_to_fit(box: QDialogButtonBox, width: int) -> None:
    """Show ``box``'s buttons in a row if that row fits ``width``, else in a column."""
    if box.orientation() == Qt.Orientation.Horizontal:
        if box.minimumSizeHint().width() > width:  # Qt's own row, exactly
            box.setOrientation(Qt.Orientation.Vertical)
    elif _button_row_estimate(box) <= width:
        box.setOrientation(Qt.Orientation.Horizontal)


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
    heading.setWordWrap(True)  # never wider than its longest word (large text)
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
        self.fit_page()

    def eventFilter(self, watched: QObject | None, event: QEvent | None) -> bool:  # noqa: N802 (Qt API name)
        handled = bool(super().eventFilter(watched, event))
        if (
            event is not None
            and event.type() == QEvent.Type.LayoutRequest
            and isinstance(watched, QWidget)
            and watched is self.widget()
        ):
            layout = watched.layout()
            if layout is not None:
                layout.activate()
            self.fit_page()
        return handled

    def fit_page(self) -> None:
        """Make the page exactly as tall as its wrapped text needs at its width.

        Qt sizes the page by its height-for-width only when the area resizes or
        the page's size hints change. Text that rewraps after that (a row that
        stacks, tiles that reflow) changes how tall the page must be without
        changing its hints, so the bottom of the page was cut off, out of reach
        of the scroll bar (Windows-sized text in the Focus Report).
        """
        page = self.widget()
        viewport = self.viewport()
        if page is None or viewport is None or not self.widgetResizable():
            return
        if not page.hasHeightForWidth():
            return
        needed = max(viewport.height(), page.heightForWidth(page.width()))
        if page.height() != needed:
            page.resize(page.width(), needed)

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
) -> tuple[QWidget, QToolButton, QScrollArea]:
    """A vertically scrolling page with a "More below" button while content is clipped:
    ``(container, more_button, scroll_area)``. Keep these rather than looking them
    up again with ``findChild``: PyQt's lookup can return a stale wrapper (see
    :func:`release_when_destroyed`).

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
    return container, more, area


def escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
