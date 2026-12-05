"""Tools → Anki Bully: settings, the Focus Report, on/off, and breaks.

The menu is installed once per :func:`~.addon.setup` and stays while the
add-on is disabled, so it can be switched back on. Ordinary menu items are
keyboard- and screen-reader-accessible through the menu bar like the rest of
Anki's menus. Text and enabled states (break status, time left) are
refreshed each time the menu opens, so no timer is needed to keep them
current.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from ..core.breaks import BREAK_MINUTES

if TYPE_CHECKING:
    from aqt.main import AnkiQt

MENU_TITLE = "Anki Bully"
SETTINGS_TEXT = "Settings…"
REPORT_TEXT = "Focus Report…"
ENABLED_TEXT = "Enabled"
END_BREAK_TEXT = "End break now"
NO_BREAK_STATUS = "No break in progress"
DISABLED_STATUS = "Anki Bully is turned off"


def break_action_text(minutes: int) -> str:
    return f"Take a {minutes}-minute break"


def format_remaining(seconds: float) -> str:
    """``m:ss``, rounded up so a break never shows 0:00 while it's still on."""
    minutes, secs = divmod(int(seconds + 0.999), 60)
    return f"{minutes}:{secs:02d}"


@dataclass(frozen=True)
class MenuActions:
    open_settings: Callable[[], None]
    open_report: Callable[[], None]
    is_enabled: Callable[[], bool]
    set_enabled: Callable[[bool], None]
    start_break: Callable[[float], None]
    end_break: Callable[[], None]
    break_remaining: Callable[[], float | None]
    """Seconds left, or ``None`` when no break is on (or tracking is off)."""


class AddonMenu:
    def __init__(self, mw: AnkiQt, actions: MenuActions) -> None:
        self._mw = mw
        self._actions = actions
        self._menu: Any = None
        self._menu_action: Any = None
        self._enabled_action: Any = None
        self._status_action: Any = None
        self._break_actions: list[Any] = []
        self._end_action: Any = None

    def install(self) -> None:
        from aqt.qt import QMenu

        a = self._actions
        menu = QMenu(MENU_TITLE, self._mw)
        settings = menu.addAction(SETTINGS_TEXT)
        if settings is not None:  # typed Optional by PyQt6; never None in practice
            settings.triggered.connect(lambda _checked=False: a.open_settings())
        report = menu.addAction(REPORT_TEXT)
        if report is not None:
            report.triggered.connect(lambda _checked=False: a.open_report())
        enabled = menu.addAction(ENABLED_TEXT)
        if enabled is not None:
            enabled.setCheckable(True)
            enabled.triggered.connect(lambda checked=False: a.set_enabled(bool(checked)))
        self._enabled_action = enabled
        menu.addSeparator()
        status = menu.addAction(NO_BREAK_STATUS)
        if status is not None:
            status.setEnabled(False)  # an informational line
        self._status_action = status
        self._break_actions = []
        for minutes in BREAK_MINUTES:
            action = menu.addAction(break_action_text(minutes))
            if action is not None:
                # triggered(bool) passes `checked` first; bind minutes as a default.
                action.triggered.connect(lambda _checked=False, m=minutes: a.start_break(m * 60.0))
                self._break_actions.append(action)
        end_action = menu.addAction(END_BREAK_TEXT)
        if end_action is not None:
            end_action.triggered.connect(lambda _checked=False: a.end_break())
        self._end_action = end_action
        menu.aboutToShow.connect(self.refresh)
        self._menu = menu
        self.refresh()
        self._menu_action = self._mw.form.menuTools.addMenu(menu)

    def refresh(self) -> None:
        if self._menu is None:
            return
        enabled = self._actions.is_enabled()
        remaining = self._actions.break_remaining() if enabled else None
        if self._enabled_action is not None:
            self._enabled_action.setChecked(enabled)
        if self._status_action is not None:
            if not enabled:
                status = DISABLED_STATUS
            elif remaining is None:
                status = NO_BREAK_STATUS
            else:
                status = f"On a break: {format_remaining(remaining)} left"
            self._status_action.setText(status)
        for action in self._break_actions:
            action.setEnabled(enabled)
        if self._end_action is not None:
            self._end_action.setEnabled(remaining is not None)

    def remove(self) -> None:
        menu, self._menu = self._menu, None
        action, self._menu_action = self._menu_action, None
        self._enabled_action = self._status_action = self._end_action = None
        self._break_actions = []
        if action is not None:
            self._mw.form.menuTools.removeAction(action)
        if menu is not None:
            menu.deleteLater()
