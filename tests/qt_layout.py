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
    QAbstractScrollArea,
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QEvent,
    QPoint,
    QScrollArea,
    QStyleFactory,
    QWidget,
    QWidgetItem,
)

from anki_bully.integration.layout import Reflow, WrapCheckBox

sip: Any = vars(_qt)["sip"]  # re-exported by aqt.qt, though not in its type stubs


def _inside_a_control(widget: QWidget, page: QWidget) -> bool:
    """Parts of a composite control (a spin box's editor, a list's viewport)."""
    parent = widget.parentWidget()
    while parent is not None and parent is not page:
        if isinstance(parent, (QAbstractSpinBox, QComboBox, QAbstractScrollArea)):
            return True
        parent = parent.parentWidget()
    return False


def clipped(area: QScrollArea) -> list[str]:
    """Visible widgets of ``area``'s page that are cut off: past the visible width,
    narrower than their own minimum, or shorter than their (wrapped) text needs."""
    page = area.widget()
    viewport = area.viewport()
    assert page is not None
    assert viewport is not None
    problems = []
    if page.width() > viewport.width():
        problems.append(f"page {page.width()} wider than the visible {viewport.width()}")
    for widget in page.findChildren(QWidget):
        if not widget.isVisibleTo(page) or _inside_a_control(widget, page):
            continue
        name = f"{type(widget).__name__} {getattr(widget, 'text', lambda: '')()!r}"
        right = widget.mapTo(page, QPoint(0, 0)).x() + widget.width()
        if right > viewport.width():
            problems.append(f"{name} ends at {right}, past {viewport.width()}")
        minimum = QWidgetItem(widget).minimumSize().width()
        if widget.width() < minimum:
            problems.append(f"{name} squeezed to {widget.width()} < {minimum}")
        if isinstance(widget, WrapCheckBox) and widget.height() < widget.heightForWidth(
            widget.width()
        ):
            problems.append(f"{name} too short for its wrapped text")
    return problems


def offscreen_styles() -> list[str]:
    """The Qt styles to test on the offscreen platform: all but macOS's native style,
    which needs a real macOS window (Qt 6.9's crashes painting tabs offscreen, with or
    without this add-on). The native macOS style is checked in a hidden real window
    instead: see docs/DEVELOPMENT.md."""
    names: list[str] = QStyleFactory.keys()  # a function, not a dict
    return [name for name in names if name.lower() != "macos"]


def rearranged(page: QWidget) -> list[str]:
    """Rows stacked or check boxes wrapped, because the page is too narrow for them."""
    found = [f"stacked {i}" for i, row in enumerate(page.findChildren(Reflow)) if row.stacked]
    found += [
        f"wrapped {box.text()!r}"
        for box in page.findChildren(WrapCheckBox)
        if box.isVisibleTo(page) and not box._native()  # not drawn as a plain check box
    ]
    return found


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
    """Objects whose Python wrapper claims a Qt class they aren't (the crash itself)."""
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
    for area in window.dialog.findChildren(QScrollArea):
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
