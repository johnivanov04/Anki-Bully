"""Export, delete and reset, with their file picker and confirmations (Qt).

Shared by the settings window's data tab and the Focus Report so both behave
the same. Each returns a short status message for the caller to show (an
empty string when the user cancelled). Only imported inside Anki (and by Qt
tests); tests replace :data:`ask` and :data:`choose_export_path`.

The outcome of every action is also written to the add-on log by
:class:`~.analytics.ProfileData`, so "see the add-on log" is always true.
A slow action (writing into a protected folder can wait for a macOS
permission prompt) isn't reported as failed: it continues in the background.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aqt.qt import QDialog, QFileDialog, QMessageBox

from ..core.storage import StorageError

if TYPE_CHECKING:
    from .addon import DataHooks

EXPORT_NAME = "anki-bully-focus.csv"


def _ask(parent: Any, title: str, text: str, details: str, action: str) -> bool:
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Icon.Warning)
    box.setWindowTitle(title)
    box.setText(text)
    box.setInformativeText(details)
    confirm = box.addButton(action, QMessageBox.ButtonRole.DestructiveRole)
    cancel = box.addButton(QMessageBox.StandardButton.Cancel)
    box.setDefaultButton(cancel)
    box.exec()
    return box.clickedButton() is confirm


def _choose_export_path(parent: Any) -> Path | None:
    # The dialog itself adds ".csv" and asks before replacing a file, so the add-on
    # writes exactly the file the user approved (on macOS, the only one it may write
    # in protected folders such as Downloads).
    dialog = QFileDialog(parent, "Export focus data")
    dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
    dialog.setFileMode(QFileDialog.FileMode.AnyFile)
    dialog.setNameFilter("CSV files (*.csv)")
    dialog.setDefaultSuffix("csv")
    dialog.selectFile(EXPORT_NAME)
    if dialog.exec() != QDialog.DialogCode.Accepted:
        return None
    files = dialog.selectedFiles()
    return Path(files[0]) if files else None


ask: Callable[[Any, str, str, str, str], bool] = _ask
choose_export_path: Callable[[Any], Path | None] = _choose_export_path


def _failure(what: str, exc: Exception) -> str:
    reason = str(exc) if isinstance(exc, StorageError) else type(exc).__name__
    return f"{what} failed: {reason}. Details are in the add-on log."


def export_csv(parent: Any, hooks: DataHooks) -> str:
    target = choose_export_path(parent)
    if target is None:
        return ""
    try:
        count = hooks.export_csv(target)
    except Exception as exc:
        return _failure("Export", exc)
    if count is None:
        return (
            f"Still saving {target.name}. If your system asks for permission to save "
            "there, allow it. The add-on log records when it's done."
        )
    sessions = "session" if count == 1 else "sessions"
    return f"Exported {count} {sessions} to {target.name}."


def delete_analytics(parent: Any, hooks: DataHooks) -> str:
    if not ask(
        parent,
        "Delete focus data",
        "Delete all focus analytics for this profile?",
        "Every saved session is deleted from this computer, including SQLite's temporary "
        "files. This can't be undone. Learned timings aren't affected.",
        "&Delete",
    ):
        return ""
    try:
        done = hooks.delete_analytics()
    except Exception as exc:
        return _failure("Deleting", exc)
    if not done:
        return (
            "Still deleting focus data in the background. Nothing recorded before you "
            "clicked Delete will be saved again."
        )
    return "Focus analytics deleted for this profile."


def reset_timings(parent: Any, hooks: DataHooks) -> str:
    if not ask(
        parent,
        "Reset learned timings",
        "Forget the timings Anki Bully has learned for this profile?",
        "Inactivity detection goes back to your fixed threshold until it has learned "
        "your pace again. Any saved copy is deleted too.",
        "&Reset",
    ):
        return ""
    try:
        done = hooks.reset_timings()
    except Exception as exc:
        return _failure("Resetting", exc)
    if not done:
        return "Learned timings reset; the saved copy is still being deleted in the background."
    return "Learned timings reset."
