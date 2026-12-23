"""TEMPORARY diagnostic (fix/windows-responsive-reliability): pytest plugin.

Run against main's code on Windows CI, where ``tests.qt_layout.chrome_problems``
crashes with an access violation in ``isVisibleTo`` (in different tests from
run to run). It replaces that function with a copy that performs the same
operations in the same order, logging each one first, line-buffered to the
file named by ``TRACE_FILE`` (written by the OS as it goes, so it survives the
crash). For every child it first records the Python wrapper's type, whether
Python created the object, its address, its real C++ class (while the list is
fresh) and its parent's class. The workflow prints the file's tail afterwards.
Removed before the branch is merged.
"""

from __future__ import annotations

import os
from typing import Any


def pytest_configure(config: Any) -> None:
    import aqt.qt as qt

    from tests import qt_layout

    sip = vars(qt)["sip"]
    log = open(os.environ["TRACE_FILE"], "a", buffering=1, encoding="utf-8")  # noqa: SIM115
    calls = [0]

    def write(text: str) -> None:
        log.write(text + "\n")

    def traced(window: Any) -> tuple[list[str], list[str]]:
        calls[0] += 1
        call = calls[0]
        write(f"== call {call} {os.environ.get('PYTEST_CURRENT_TEST', '')}")
        areas = window.findChildren(qt.QScrollArea)
        children = window.findChildren(qt.QWidget)
        for number, widget in enumerate(children):
            parent = widget.parentWidget()
            write(
                f"#{number} {sip.unwrapinstance(widget):#x} wrapper={type(widget).__name__} "
                f"py={sip.ispycreated(widget)} class={widget.metaObject().className()} "
                f"parent={parent.metaObject().className() if parent is not None else None}"
            )
        widths: list[str] = []
        heights: list[str] = []
        for number, widget in enumerate(children):
            write(f"{call}#{number} isVisibleTo")
            if not widget.isVisibleTo(window):
                continue
            write(f"{call}#{number} parentWidget/isAncestorOf/inside")
            if (
                widget.parentWidget() is None
                or any(area.isAncestorOf(widget) for area in areas)
                or qt_layout._inside_a_control(widget, window)
                or isinstance(widget, qt.QToolButton)
            ):
                continue
            write(f"{call}#{number} label")
            name = qt_layout._label(widget)
            write(f"{call}#{number} mapTo")
            right = widget.mapTo(window, qt.QPoint(0, 0)).x() + widget.width()
            if right > window.width():
                widths.append(f"{name} ends at {right}, past {window.width()}")
            write(f"{call}#{number} QWidgetItem.minimumSize")
            minimum = qt.QWidgetItem(widget).minimumSize().width()
            if widget.width() < minimum and not isinstance(widget, qt.QTabBar):
                widths.append(f"{name} squeezed to {widget.width()} < {minimum}")
                chain = []
                node = widget
                while node is not None and node is not window:
                    chain.append(node.metaObject().className())
                    node = node.parentWidget()
                write(f"[squeezed] {name}: {' < '.join(chain)}")
            write(f"{call}#{number} heightForWidth")
            if (
                widget.layout() is None
                and widget.hasHeightForWidth()
                and widget.height() < widget.heightForWidth(widget.width())
            ):
                heights.append(f"{name} too short")
        write(f"{call} done")
        return widths, heights

    qt_layout.chrome_problems = traced
