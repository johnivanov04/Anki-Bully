"""Tools → Anki Bully: a minimal menu for intentional breaks.

Ordinary menu items are keyboard- and screen-reader-accessible through the
menu bar like the rest of Anki's menus. The "End break" item's text and
enabled state are refreshed each time the menu opens, so no timer is needed
to keep it current.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from ..core.breaks import BREAK_MINUTES

if TYPE_CHECKING:
    from aqt.main import AnkiQt

MENU_TITLE = "Anki Bully"
END_BREAK_TEXT = "End break now"


def break_action_text(minutes: int) -> str:
    return f"Take a {minutes}-minute break"


class BreakMenu:
    def __init__(
        self,
        mw: AnkiQt,
        *,
        start_break: Callable[[float], None],
        end_break: Callable[[], None],
        break_remaining: Callable[[], float | None],
    ) -> None:
        self._mw = mw
        self._start_break = start_break
        self._end_break = end_break
        self._break_remaining = break_remaining
        self._menu: Any = None
        self._menu_action: Any = None
        self._end_action: Any = None

    def install(self) -> None:
        from aqt.qt import QMenu

        menu = QMenu(MENU_TITLE, self._mw)
        for minutes in BREAK_MINUTES:
            action = menu.addAction(break_action_text(minutes))
            if action is not None:  # typed Optional by PyQt6; never None in practice
                # triggered(bool) passes `checked` first; bind minutes as a default.
                action.triggered.connect(
                    lambda _checked=False, m=minutes: self._start_break(m * 60.0)
                )
        menu.addSeparator()
        end_action = menu.addAction(END_BREAK_TEXT)
        if end_action is not None:
            end_action.triggered.connect(lambda _checked=False: self._end_break())
        self._end_action = end_action
        menu.aboutToShow.connect(self.refresh)
        self._menu = menu
        self.refresh()
        self._menu_action = self._mw.form.menuTools.addMenu(menu)

    def refresh(self) -> None:
        if self._end_action is None:
            return
        remaining = self._break_remaining()
        if remaining is None:
            self._end_action.setText(END_BREAK_TEXT)
            self._end_action.setEnabled(False)
        else:
            minutes, seconds = divmod(int(remaining + 0.999), 60)
            self._end_action.setText(f"{END_BREAK_TEXT} ({minutes}:{seconds:02d} left)")
            self._end_action.setEnabled(True)

    def remove(self) -> None:
        menu, self._menu = self._menu, None
        action, self._menu_action = self._menu_action, None
        self._end_action = None
        if action is not None:
            self._mw.form.menuTools.removeAction(action)
        if menu is not None:
            menu.deleteLater()
