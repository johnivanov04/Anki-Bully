"""TEMPORARY diagnostic (fix/windows-responsive-reliability): pytest plugin.

Run against main's code on Windows CI, where test_settings_warning_banners_fit
crashed with an access violation in ``isVisibleTo`` inside
``tests.qt_layout.chrome_problems``. Before each original call, it logs every
child that ``findChildren(QWidget)`` returns: the Python wrapper's type, whether
Python created the object, its address, then its real C++ class. A wrapper whose
type disagrees with the C++ class is a stale wrapper; a crash right after a
wrapper line names the object. It also logs the parent chain of any widget the
original check reports as squeezed. Removed before the branch is merged.
"""

from __future__ import annotations

import os
import sys
from typing import Any


def _chain(widget: Any, window: Any) -> str:
    names = []
    while widget is not None and widget is not window:
        names.append(widget.metaObject().className())
        widget = widget.parentWidget()
    return " < ".join(names)


def pytest_configure(config: Any) -> None:
    import aqt.qt as qt

    from tests import qt_layout

    sip = vars(qt)["sip"]
    original = qt_layout.chrome_problems

    def traced(window: Any) -> Any:
        test = os.environ.get("PYTEST_CURRENT_TEST", "")
        out = sys.stderr
        if "banners" in test:
            children = window.findChildren(qt.QWidget)
            out.write(f"[trace] {test}: {len(children)} children\n")
            for widget in children:
                out.write(
                    f"[trace] {sip.unwrapinstance(widget):#x} wrapper={type(widget).__name__} "
                    f"pycreated={sip.ispycreated(widget)}\n"
                )
                out.flush()
                out.write(f"[trace]   class={widget.metaObject().className()}\n")
                out.flush()
            del children, widget
        widths, heights = original(window)
        if any("squeezed" in problem for problem in widths):
            for widget in window.findChildren(qt.QWidget):
                if (
                    widget.isVisibleTo(window)
                    and widget.width() < qt.QWidgetItem(widget).minimumSize().width()
                ):
                    out.write(f"[squeezed] {test}: {_chain(widget, window)}\n")
            out.flush()
        return widths, heights

    qt_layout.chrome_problems = traced
