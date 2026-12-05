"""Layout helpers shared by the settings window and the Focus Report.

The Phase 4.1 lessons in one place: windows start at a size that fits the
screen, hierarchy comes from fonts derived from the window's own font (never
colors), descriptions are short with details in tooltips that screen readers
also get, and scrolling pages show a "More below" button while content is
clipped. Only imported inside Anki (and by Qt tests).
"""

from __future__ import annotations

from aqt.qt import QFont, QLabel, QScrollArea, Qt, QToolButton, QVBoxLayout, QWidget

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


def scroll_with_more(content: QWidget, font: QFont, tip: str) -> tuple[QWidget, QToolButton]:
    """A vertically scrolling page with a "More below" button while content is clipped."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QScrollArea.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(content)
    more = QToolButton()
    more.setText(MORE_BELOW_TEXT)
    more.setAutoRaise(True)
    more.setFont(font)
    more.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    set_tip(more, tip)
    container = QWidget()
    column = QVBoxLayout(container)
    column.setContentsMargins(0, 0, 0, 0)
    column.setSpacing(0)
    column.addWidget(area, 1)
    column.addWidget(more, 0, Qt.AlignmentFlag.AlignHCenter)
    bar = area.verticalScrollBar()
    if bar is not None:

        def update() -> None:
            more.setVisible(bar.maximum() > 0 and bar.value() < bar.maximum())

        bar.rangeChanged.connect(lambda _low, _high: update())
        bar.valueChanged.connect(lambda _value: update())
        more.clicked.connect(lambda _checked=False: bar.setValue(bar.value() + bar.pageStep()))
        update()
    return container, more


def escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
