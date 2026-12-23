"""Geometry checks shared by the Qt window tests (imported only once aqt is available).

They check what a person would see: nothing in a scrolling page is cut off or
squeezed, whatever the platform's fonts and style. Fixed pixel sizes or
column counts aren't asserted, because those rightly differ between macOS,
Windows and Linux.
"""

from __future__ import annotations

import gc
import types
from typing import Any

import aqt.qt as _qt
from aqt.qt import (
    QAbstractButton,
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDialogButtonBox,
    QEvent,
    QFont,
    QFontMetrics,
    QFormLayout,
    QGridLayout,
    QLayout,
    QLayoutItem,
    QPoint,
    QScrollArea,
    QStyleFactory,
    QTabWidget,
    QWidget,
    QWidgetItem,
)

from anki_bully.integration.layout import SCREEN_FRACTION, Reflow, WrapCheckBox

sip: Any = vars(_qt)["sip"]  # re-exported by aqt.qt, though not in its type stubs


#: Controls checked as a whole: their insides are Qt's own (a spin box's editor, a
#: combo box's popup, a list's viewport and scroll bars, a button box's standard
#: buttons, a tab widget's tab bar).
COMPOSITE = (
    QAbstractSpinBox,
    QComboBox,
    QAbstractScrollArea,
    QDialogButtonBox,
    QTabWidget,
    QAbstractButton,
)


def laid_out(root: QWidget, *, hidden: bool = False) -> list[QWidget]:
    """The visible widgets the add-on placed in ``root``, found through its layouts.

    Never ``findChildren(QWidget)``: that also wraps every object Qt created
    internally (scroll bars, viewports, popups, standard buttons). Their Python
    wrappers are exactly what PyQt can't track, and touching a stale one crashes
    (Windows CI: an access violation in ``isVisibleTo`` while walking all of a
    dialog's children; Linux CI before that). Composite controls
    (:data:`COMPOSITE`) are returned, but not entered. ``hidden`` includes
    hidden widgets (and their contents) too.
    """
    # A loop, not closures calling each other: such closures form a reference
    # cycle that keeps every wrapper they touched alive until Python's garbage
    # collector runs, which is how stale wrappers come about.
    found: list[QWidget] = []
    layouts: list[QLayout] = []
    if (top := root.layout()) is not None:
        layouts.append(top)
    while layouts:
        layout = layouts.pop(0)
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if item is None:
                continue
            widget = item.widget()
            if widget is None:
                if (inner := item.layout()) is not None:
                    layouts.append(inner)
                continue
            if widget.isHidden() and not hidden:
                continue
            found.append(widget)
            own = widget.layout()
            if own is not None and not isinstance(widget, COMPOSITE):
                layouts.append(own)
    return found


def _problems(widget: QWidget, root: QWidget, visible_width: int, name: str) -> list[str]:
    """Cut off at the right, squeezed below its minimum, or too short for its text."""
    problems = []
    right = widget.mapTo(root, QPoint(0, 0)).x() + widget.width()
    if right > visible_width:
        problems.append(f"{name} ends at {right}, past {visible_width}")
    minimum = QWidgetItem(widget).minimumSize().width()
    if widget.width() < minimum:
        problems.append(f"{name} squeezed to {widget.width()} < {minimum}")
    # Wrapping text (labels, Wrap* controls): tall enough for every wrapped line.
    if (
        widget.layout() is None
        and widget.hasHeightForWidth()
        and widget.height() < widget.heightForWidth(widget.width())
    ):
        problems.append(
            f"{name} too short for its wrapped text: "
            f"{widget.height()} < {widget.heightForWidth(widget.width())}"
        )
    return problems


def clipped(area: QScrollArea) -> list[str]:
    """Visible widgets of ``area``'s page that are cut off: past the visible width,
    narrower than their own minimum, or shorter than their (wrapped) text needs.
    Widgets drawn by a style, and text that wraps (labels, ``Wrap*`` controls),
    are covered alike; :func:`explain_minimum_width` says why a page is too wide."""
    page = area.widget()
    viewport = area.viewport()
    assert page is not None
    assert viewport is not None
    visible = viewport.width()
    problems = []
    if page.width() > visible:
        problems.append(f"page {page.width()} wider than the visible {visible}")
    for widget in laid_out(page):
        problems += _problems(widget, page, visible, _label(widget))
    return problems


# -- Text sizes ----------------------------------------------------------------------------------

#: Text is sized by how wide this sentence is drawn, as well as by plain scale factors.
REFERENCE_TEXT = "Read messages aloud (AI-generated natural voice)"

#: Windows CI's offscreen fonts draw text far wider than macOS's or Linux's at the same
#: scale: there, 2.4x and 2.8x made the Alerts page 886 and 1026 px wide, widths that
#: need about 5.5x and 6.5x here. So besides scale factors, tests use these sentence
#: widths in pixels, the same on every platform: what failed on Windows is checked
#: everywhere.
WINDOWS_CI_TEXT = {"windows-2.4x": 1420, "windows-2.8x": 1660}

#: Every text size the layout tests use: scale factors, then Windows CI's widths.
TEXT_SIZES: list[float | str] = [1.0, 1.6, 2.0, 2.4, 2.8, *WINDOWS_CI_TEXT]


def sized_font(base: QFont, size: float | str) -> QFont:
    """``base`` scaled by ``size``, or sized so :data:`REFERENCE_TEXT` is as wide as
    the named :data:`WINDOWS_CI_TEXT` width (within a pixel or two)."""
    font = QFont(base)
    if isinstance(size, float):
        font.setPointSizeF(base.pointSizeF() * size)
        return font
    target = WINDOWS_CI_TEXT[size]
    low, high = base.pointSizeF(), base.pointSizeF() * 12
    for _ in range(30):
        middle = (low + high) / 2
        font.setPointSizeF(middle)
        if QFontMetrics(font).horizontalAdvance(REFERENCE_TEXT) < target:
            low = middle
        else:
            high = middle
    font.setPointSizeF(high)
    return font


# -- The fixed parts of a window -------------------------------------------------------------------


def screen_height_limit(window: QWidget) -> int:
    """The tallest a window may get (the add-on's share of the screen's height)."""
    screen = window.screen()
    assert screen is not None
    return int(screen.availableGeometry().height() * SCREEN_FRACTION[1])


def chrome_problems(window: QWidget) -> tuple[list[str], list[str]]:
    """Problems with the controls around a window's scrolling pages (banners, the
    Enable check box, tab widget, button box): ``(widths, heights)``.

    ``widths`` lists controls cut off at the right or squeezed narrower than their
    minimum: never acceptable. ``heights`` lists controls shorter than their
    wrapped text needs, which only a screen too short for the window may cause
    (see :func:`screen_height_limit`). The pages themselves are checked by
    :func:`clipped`.
    """
    widths: list[str] = []
    heights: list[str] = []
    for widget in laid_out(window):
        if isinstance(widget, (QScrollArea, QTabWidget)):
            # A page, or the pages' tab widget: the pages are checked by clipped(),
            # and a tab bar scrolls its tabs; only the right edge matters here.
            name = _label(widget)
            right = widget.mapTo(window, QPoint(0, 0)).x() + widget.width()
            if right > window.width():
                widths.append(f"{name} ends at {right}, past {window.width()}")
            continue
        for problem in _problems(widget, window, window.width(), _label(widget)):
            (heights if "too short" in problem else widths).append(problem)
    return widths, heights


def _label(widget: QWidget) -> str:
    text = getattr(widget, "text", None)
    shown = text() if callable(text) else ""
    if not shown and isinstance(widget, QComboBox):
        shown = widget.currentText()
    shown = str(shown).replace("\n", " ")
    return f"{type(widget).__name__} {shown[:40]!r}"


class _Explainer:
    """explain_minimum_width's walk. Methods, not nested closures calling each other:
    those form a reference cycle that keeps the wrappers they touched alive until the
    garbage collector runs (the stale-wrapper hazard)."""

    def __init__(self, everything: bool) -> None:
        self.everything = everything
        self.lines: list[str] = []

    def describe(self, widget: QWidget) -> str:
        geometry = widget.geometry()
        return (
            f"{_label(widget)} (minimumSizeHint {widget.minimumSizeHint().width()}, "
            f"sizeHint {widget.sizeHint().width()}, "
            f"{widget.sizePolicy().horizontalPolicy().name}, "
            f"at x={geometry.x()} w={geometry.width()})"
        )

    def visit_widget(self, depth: int, widget: QWidget, minimum: int, room: int, cell: str) -> None:
        self.lines.append(f"{'  ' * depth}{minimum:>5}{cell} {self.describe(widget)}")
        layout = widget.layout()
        if layout is None or isinstance(widget, (QComboBox, QAbstractSpinBox)):
            return
        if minimum <= room and not self.everything:
            return
        own = widget.contentsMargins()
        self.visit_layout(depth + 1, layout, room - own.left() - own.right(), "")
        if own.left() or own.right():
            self.lines.append(
                f"{'  ' * (depth + 1)}(plus the widget's own margins {own.left()}+{own.right()})"
            )

    def visit_layout(self, depth: int, layout: QLayout, room: int, cell: str) -> None:
        margins = layout.contentsMargins()
        self.lines.append(
            f"{'  ' * depth}{layout.minimumSize().width():>5}{cell} {type(layout).__name__} "
            f"(margins {margins.left()}+{margins.right()})"
        )
        inner = room - margins.left() - margins.right()
        for index in range(layout.count()):
            item = layout.itemAt(index)
            if item is None or item.isEmpty():
                continue
            where = ""
            if isinstance(layout, QGridLayout):
                row, column, _rows, _columns = layout.getItemPosition(index)
                where = f" [row {row}, col {column}]"
            elif isinstance(layout, QFormLayout):
                row, role = layout.getItemPosition(index)
                where = f" [row {row}, {getattr(role, 'name', role)}]"
            self.visit_item(depth + 1, item, inner, where)

    def visit_item(self, depth: int, item: QLayoutItem, room: int, cell: str) -> None:
        minimum = item.minimumSize().width()
        widget = item.widget()
        if widget is not None:
            self.visit_widget(depth, widget, minimum, room, cell)
        elif (inner := item.layout()) is not None:
            if minimum > room or self.everything:
                self.visit_layout(depth, inner, room, cell)
            else:
                self.lines.append(f"{'  ' * depth}{minimum:>5}{cell} {type(inner).__name__}")


def explain_minimum_width(root: QWidget, available: int, *, everything: bool = False) -> list[str]:
    """Why ``root`` can't be narrower than its minimum: its layout tree, with each
    item's minimum width.

    A layout or widget whose minimum exceeds the room it has is expanded, listing
    every child (with its grid cell) and expanding, in turn, the children too wide
    for the room left inside the margins. So a failure points straight at the
    widgets that can't shrink, or at a row whose columns add up to too much. Each
    widget line shows its minimum, ``minimumSizeHint``, ``sizeHint``, horizontal
    size policy and actual geometry. A diagnostic for failure messages; it asserts
    nothing. ``everything`` expands the whole tree.
    """
    explainer = _Explainer(everything)
    explainer.visit_widget(0, root, QWidgetItem(root).minimumSize().width(), available, "")
    return explainer.lines


def offscreen_styles() -> list[str]:
    """The Qt styles to test on the offscreen platform: all but macOS's native style,
    which needs a real macOS window (Qt 6.9's crashes painting tabs offscreen, with or
    without this add-on). The native macOS style is checked in a hidden real window
    instead: see docs/DEVELOPMENT.md."""
    names: list[str] = QStyleFactory.keys()  # a function, not a dict
    return [name for name in names if name.lower() != "macos"]


def rearranged(page: QWidget) -> list[str]:
    """Rows stacked or check boxes wrapped, because the page is too narrow for them."""
    rows = [w for w in laid_out(page, hidden=True) if isinstance(w, Reflow)]
    found = [f"stacked {i}" for i, row in enumerate(rows) if row.stacked]
    found += [
        f"wrapped {box.text()!r}"
        for box in laid_out(page)  # visible ones
        if isinstance(box, WrapCheckBox) and not box._native()  # not a plain check box
    ]
    return found


# -- Finding a window's parts without searching its children ------------------------------------
# The windows keep references to what they created; tests use those and the layouts,
# never findChild/findChildren (see laid_out).


def scroll_areas(window: Any) -> list[QScrollArea]:
    """The settings window's tab pages, or the report's single page."""
    areas = getattr(window, "_scroll_areas", None)
    return list(areas) if areas is not None else [window._area]


def pages(window: Any) -> list[QWidget]:
    """The widgets inside :func:`scroll_areas` (the add-on's own pages)."""
    found = []
    for area in scroll_areas(window):
        page = area.widget()
        assert page is not None
        found.append(page)
    return found


def button_box(window: Any) -> QDialogButtonBox:
    """The window's button box (the add-on creates it and places it in the dialog)."""
    boxes = [w for w in laid_out(window.dialog, hidden=True) if isinstance(w, QDialogButtonBox)]
    assert len(boxes) == 1, boxes
    return boxes[0]


def all_widgets(window: Any) -> list[QWidget]:
    """Everything the add-on placed in a window, hidden or not: the dialog's own rows
    (the switch, banners, buttons) and every page's contents."""
    found = laid_out(window.dialog, hidden=True)
    for page in pages(window):
        found += laid_out(page, hidden=True)
    return found


def wrapped_controls(page: QWidget) -> list[str]:
    """Wrapping controls (``Wrap*``) drawn wrapped rather than as native controls."""
    return [
        _label(widget) for widget in laid_out(page) if getattr(widget, "wrapped", False) is True
    ]


def settle(app: Any) -> None:
    """Run the event loop twice: Qt deletes closed windows, then the connections."""
    for _ in range(2):
        app.processEvents()
        app.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)


def stale_wrappers(root: object, limit: int = 50_000) -> list[str]:
    """Widget wrappers reachable from ``root`` whose widget Qt has deleted without
    PyQt noticing (it can't, for objects Qt created itself). PyQt may hand such a
    wrapper back for a different object later created at the same address."""
    live = {sip.unwrapinstance(widget) for widget in QApplication.allWidgets()}
    found: list[str] = []
    seen: set[int] = set()
    todo: list[object] = [root]
    while todo and len(seen) < limit:
        obj = todo.pop()
        if id(obj) in seen or isinstance(obj, (types.ModuleType, type, types.FrameType)):
            continue
        seen.add(id(obj))
        alive = isinstance(obj, QWidget) and not sip.isdeleted(obj)
        if alive and sip.unwrapinstance(obj) not in live:
            found.append(type(obj).__name__)
        if isinstance(obj, types.FunctionType):
            todo.extend(obj.__closure__ or ())  # not __globals__: the whole program
            continue
        todo.extend(gc.get_referents(obj))
    return found


def mistyped_children(root: QWidget) -> list[str]:
    """Objects whose Python wrapper claims a Qt class they aren't (the crash itself).

    The one deliberate ``findChildren`` in the tests: it is the detector, so it has to
    see every child. It only calls ``QObject`` methods (``inherits``, ``metaObject``),
    which are safe on any wrapper of a live object, whatever class the wrapper claims;
    the crashes came from calling a ``QWidget`` method on a wrapper of a layout.
    """
    from aqt.qt import QObject

    wrong = []
    for child in root.findChildren(QObject):
        qt_class = next(c for c in type(child).__mro__ if c.__module__.startswith("PyQt"))
        meta = child.metaObject()
        if not child.inherits(qt_class.__name__) and meta is not None:
            wrong.append(f"{qt_class.__name__} wrapper on a {meta.className()}")
    return wrong


def open_use_and_close(app: Any, window: Any, *, settle_after: bool = True) -> None:
    """Show a window, touch everything in it (as the layout checks do, wrapping Qt's
    own child widgets), then close it and let Qt delete it."""
    window.show()
    app.processEvents()
    for width in (window.dialog.minimumWidth(), 900, window.dialog.minimumWidth()):
        window.dialog.resize(width, 600)  # resize events run Python code in the windows
        app.processEvents()
    for area in scroll_areas(window):
        clipped(area)
        area.verticalScrollBar()
    window.close()
    if settle_after:
        settle(app)


def _plain_object(value: Any) -> bool:
    """A helper object with attributes (not a class or a function)."""
    has_attributes = isinstance(getattr(value, "__dict__", None), dict)
    return has_attributes and not isinstance(value, type) and not callable(value)


def kept_qt_objects(window: object) -> list[Any]:
    """The Qt objects ``window`` keeps in its attributes (including in lists, dicts
    and helper objects)."""
    found: list[Any] = []
    for value in vars(window).values():
        _collect_qt(value, 0, found)
    return found


def _collect_qt(value: Any, level: int, found: list[Any]) -> None:
    # A plain function, not a closure that calls itself: such a closure is a
    # reference cycle that keeps ``found`` (and the wrappers in it, with their
    # Qt-created children) alive until Python's garbage collector runs, which is
    # exactly the stale-wrapper hazard these tests look for.
    from aqt.qt import QLayoutItem, QObject

    if isinstance(value, (QObject, QLayoutItem)):
        found.append(value)
    elif level < 3 and isinstance(value, dict):
        for item in value.values():
            _collect_qt(item, level + 1, found)
    elif level < 3 and isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            _collect_qt(item, level + 1, found)
    elif level < 3 and _plain_object(value):
        for item in vars(value).values():
            _collect_qt(item, level + 1, found)
