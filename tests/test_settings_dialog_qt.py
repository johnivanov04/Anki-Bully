"""The real Qt settings dialog, driven offscreen.

Needs Anki's ``aqt`` and PyQt6 (``pip install --group anki``); skipped
otherwise. Run with ``QT_QPA_PLATFORM=offscreen``. The static theme check
lives in ``test_settings_model.py`` so it always runs.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterator
from typing import Any

import pytest

from anki_bully.core.config import NUMBER_RANGES, AddonConfig, config_to_raw
from anki_bully.core.distraction import DistractionKind
from anki_bully.core.messages import MESSAGES, Personality
from anki_bully.core.settings import PRIVACY_POINTS
from anki_bully.integration.previews import PREVIEW_TAG, PreviewService
from tests.test_previews import FakePreviewNotifier, FakePreviewSpeaker
from tests.test_settings_model import EVERY_OPTION

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
qt = pytest.importorskip("aqt.qt", reason="needs Anki's aqt and PyQt6")
from anki_bully.integration import settings_dialog  # noqa: E402
from anki_bully.integration.addon import SettingsHooks  # noqa: E402
from anki_bully.integration.settings_dialog import SettingsWindow  # noqa: E402
from tests import qt_layout  # noqa: E402


@pytest.fixture(scope="module")
def app() -> Any:
    return qt.QApplication.instance() or qt.QApplication([])


class Store:
    def __init__(self, raw: dict[str, Any] | None) -> None:
        self.raw = raw
        self.saved: list[dict[str, Any]] = []
        self.closed = 0
        self.speaker = FakePreviewSpeaker()
        self.notifier = FakePreviewNotifier()
        self.notices: list[str] = []

    def load(self) -> dict[str, Any] | None:
        return None if self.raw is None else dict(self.raw)

    def save(self, raw: dict[str, Any]) -> None:
        self.saved.append(raw)
        self.raw = raw

    def make_previews(self, _parent: Any) -> PreviewService:
        return PreviewService(
            speaker=self.speaker,
            notifier=self.notifier,
            show_notice=self.notices.append,
            audio_playing=lambda: False,
            logger=logging.getLogger("test.qt"),
        )

    def on_closed(self) -> None:
        self.closed += 1


@pytest.fixture
def store() -> Store:
    return Store({**config_to_raw(AddonConfig()), "future": [1, 2]})


@pytest.fixture
def window(app: Any, store: Store) -> Iterator[SettingsWindow]:
    hooks = SettingsHooks(
        load_config=store.load,
        save_config=store.save,
        make_previews=store.make_previews,
        on_closed=store.on_closed,
        logger=logging.getLogger("test.qt"),
    )
    win = SettingsWindow(None, hooks)
    win.show()
    yield win
    win.close()


def test_loads_every_option_into_widgets(app: Any, store: Store) -> None:
    store.raw = dict(EVERY_OPTION)
    win = SettingsWindow(None, _hooks(store))
    try:
        assert not win._enabled.isChecked()
        assert win._personality_buttons[Personality.RUTHLESS].isChecked()
        assert win._threshold.value() == 90.5
        assert not win._adaptive.isChecked()
        assert not win._focus.isChecked()
        assert win._grace.value() == 12
        assert not win._interventions.isChecked()
        assert win._cooldown.value() == 0
        assert win._escalation.isChecked()
        assert win._reminders.isChecked()
        assert win._interval.value() == 45
        assert not win._visual.isChecked()
        assert win._system.isChecked()
        assert win._voice.isChecked()
        assert win._volume.value() == 35
        assert win._voice_type.currentData() == "natural"
        assert win._custom_list.count() == 1  # "Any" category first
    finally:
        win.close()


def _hooks(store: Store) -> SettingsHooks:
    return SettingsHooks(
        load_config=store.load,
        save_config=store.save,
        make_previews=store.make_previews,
        on_closed=store.on_closed,
        logger=logging.getLogger("test.qt"),
    )


def test_spin_boxes_use_the_full_supported_ranges(window: SettingsWindow) -> None:
    boxes = {
        "inactivity_threshold_seconds": window._threshold,
        "focus_loss_grace_seconds": window._grace,
        "intervention_cooldown_seconds": window._cooldown,
        "reminder_interval_seconds": window._interval,
    }
    for name, box in boxes.items():
        assert (box.minimum(), box.maximum()) == NUMBER_RANGES[name], name
    assert (window._volume.minimum(), window._volume.maximum()) == (0, 100)


def test_editing_and_saving(window: SettingsWindow, store: Store) -> None:
    window._personality_buttons[Personality.STRICT].setChecked(True)
    window._threshold.setValue(42)
    window._voice.setChecked(True)
    window._volume.setValue(25)
    window._reminders.setChecked(True)
    window._interval.setValue(15)
    assert window.save()
    raw = store.saved[-1]
    assert raw["personality"] == "strict"
    assert raw["inactivity_threshold_seconds"] == 42
    assert raw["voice_interventions"] is True
    assert raw["voice_volume"] == 0.25
    assert raw["persistent_reminders"] is True
    assert raw["reminder_interval_seconds"] == 15
    assert raw["future"] == [1, 2], "unknown keys preserved"
    assert not window.is_open
    assert store.closed == 1
    assert store.speaker.stops == [PREVIEW_TAG], "previews stop when the window closes"


def test_saving_unchanged_settings_writes_nothing(window: SettingsWindow, store: Store) -> None:
    assert window.save()
    assert store.saved == []
    assert not window.is_open


def test_cancel_discards_changes(window: SettingsWindow, store: Store) -> None:
    window._escalation.setChecked(True)
    window.dialog.reject()  # Cancel, Esc and the close button all reject
    assert store.saved == []
    assert store.closed == 1
    assert not window.is_open


def test_restore_defaults_needs_save(app: Any, store: Store) -> None:
    store.raw = dict(EVERY_OPTION)
    win = SettingsWindow(None, _hooks(store))
    win.show()
    win.restore_defaults()
    assert win._enabled.isChecked()
    assert win._personality_buttons[Personality.FRIENDLY].isChecked()
    assert win._custom_list.count() == 0
    assert "Click Save to apply them" in win._status.text()
    assert store.saved == []
    win.dialog.reject()
    assert store.saved == [], "Cancel after Restore Defaults keeps the old settings"


def test_restore_defaults_then_save(app: Any, store: Store) -> None:
    store.raw = dict(EVERY_OPTION)
    win = SettingsWindow(None, _hooks(store))
    win.show()
    win.restore_defaults()
    assert win.save()
    assert store.saved[-1] == config_to_raw(AddonConfig())


def test_custom_message_editor(window: SettingsWindow) -> None:
    window._category.setCurrentIndex(1)  # Inactivity
    window._add_custom()
    item = window._custom_list.item(0)
    assert item is not None
    item.setText("Eyes on the card.")
    window._add_custom()
    window._custom_list.setCurrentRow(1)
    window._remove_custom()
    assert window.session.custom("inactivity") == ["Eyes on the card."]
    window._category.setCurrentIndex(2)  # Focus loss
    assert window._custom_list.count() == 0
    window._category.setCurrentIndex(1)
    assert window._custom_list.count() == 1


def test_invalid_custom_message_blocks_saving(window: SettingsWindow, store: Store) -> None:
    window._tabs.setCurrentIndex(2)
    window._add_custom()
    item = window._custom_list.item(0)
    assert item is not None
    item.setText("x" * 201)
    assert not window.save()
    assert store.saved == []
    assert window.is_open
    assert "longer than 200 characters" in window._status.text()
    assert window._tabs.currentIndex() == 0


def test_blank_custom_messages_are_ignored(window: SettingsWindow, store: Store) -> None:
    window._add_custom()
    item = window._custom_list.item(0)
    assert item is not None
    item.setText("   ")
    window._escalation.setChecked(True)
    assert window.save()
    assert store.saved[-1]["custom_messages"]["any"] == []


def test_previews_show_real_library_messages(window: SettingsWindow) -> None:
    window._personality_buttons[Personality.STRICT].setChecked(True)
    shown = set(window.sample_texts)
    library = set(MESSAGES[Personality.STRICT][DistractionKind.INACTIVITY])
    assert len(shown) == 3
    assert shown <= library
    window._new_samples()
    more = set(window.sample_texts)
    assert more <= library
    assert more != shown


def test_ruthless_is_labelled_and_not_the_default(window: SettingsWindow) -> None:
    assert window._personality_buttons[Personality.FRIENDLY].isChecked()
    ruthless = window._personality_buttons[Personality.RUTHLESS]
    assert "profanity" in ruthless.text(), "visible before it's selected"
    assert "Contains profanity" in ruthless.toolTip()
    assert "profanity" not in window._personality_note.text()
    ruthless.setChecked(True)
    assert "<b>Warning: Contains profanity" in window._personality_note.text()


def test_test_buttons_use_draft_settings(window: SettingsWindow, store: Store) -> None:
    window._volume.setValue(30)
    window._test_voice()
    assert store.speaker.calls[-1][1] == 0.3
    assert store.speaker.calls[-1][2] == PREVIEW_TAG
    assert window._status.text() == "Speaking a sample at 30% volume."
    window._test_notification()
    assert store.notices
    assert "OS notification sent" in window._status.text()


def test_external_change_shows_a_banner_and_reload(window: SettingsWindow, store: Store) -> None:
    window.config_changed_externally()
    assert not window._external_banner.isVisibleTo(window.dialog), "nothing changed yet"
    store.raw = {**(store.raw or {}), "escalation": True}
    window.config_changed_externally()
    assert window._external_banner.isVisibleTo(window.dialog)
    window._reload()
    assert window._escalation.isChecked()
    assert not window._external_banner.isVisibleTo(window.dialog)


@pytest.mark.parametrize("choice", ["overwrite", "reload", "cancel"])
def test_conflicting_save(
    window: SettingsWindow, store: Store, monkeypatch: pytest.MonkeyPatch, choice: str
) -> None:
    window._personality_buttons[Personality.STRICT].setChecked(True)
    store.raw = {**(store.raw or {}), "voice_volume": 0.1}  # changed elsewhere
    monkeypatch.setattr(window, "_ask_conflict", lambda: choice)
    saved = window.save()
    if choice == "overwrite":
        assert saved
        assert store.saved[-1]["personality"] == "strict"
    elif choice == "reload":
        assert not saved
        assert store.saved == []
        assert window._volume.value() == 10
        assert window._personality_buttons[Personality.FRIENDLY].isChecked()
    else:
        assert not saved
        assert store.saved == []
        assert window.is_open


def test_dependent_controls_follow_their_switches(window: SettingsWindow) -> None:
    window._voice.setChecked(False)
    assert not window._volume.isEnabled()
    window._voice.setChecked(True)
    assert window._volume.isEnabled()
    window._interventions.setChecked(False)
    assert not window._voice.isEnabled()
    assert not window._volume.isEnabled()
    window._focus.setChecked(False)
    assert not window._grace.isEnabled()


def test_keyboard_access(window: SettingsWindow) -> None:
    tabs = [window._tabs.tabText(i) for i in range(window._tabs.count())]
    assert tabs == ["&Personality", "&Detection", "&Alerts", "Yo&ur data", "Pri&vacy"]
    buttons = qt_layout.button_box(window)
    save = buttons.button(qt.QDialogButtonBox.StandardButton.Save)
    assert save is not None
    assert save.isDefault()
    # Enter means Save, whichever button has focus: no other push button becomes
    # the default when focused (set on each button, never by searching the dialog).
    pushes = [p for p in buttons.buttons() if isinstance(p, qt.QPushButton)]
    for page in qt_layout.pages(window):
        pushes += [
            w for w in qt_layout.laid_out(page, hidden=True) if isinstance(w, qt.QPushButton)
        ]
    assert len(pushes) > 10
    assert [p.text() for p in pushes if p.autoDefault()] == [save.text()]
    boxes = [w for w in qt_layout.all_widgets(window) if isinstance(w, qt.QCheckBox)]
    assert len(boxes) > 10
    for box in boxes:
        assert "&" in box.text(), box.text()


def _labels(window: SettingsWindow) -> list[Any]:
    return [w for w in qt_layout.all_widgets(window) if isinstance(w, qt.QLabel)]


def test_closing_via_close_reports_once(window: SettingsWindow, store: Store) -> None:
    window.close()
    window.close()
    assert store.closed == 1


# -- Phase 4.1: layout polish ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("available", "size", "minimum"),
    [
        ((2560, 1440), (600, 580), (420, 340)),  # large display: preferred size
        ((1280, 800), (600, 580), (420, 340)),  # 13" laptop
        ((1024, 640), (600, 544), (420, 340)),  # small display: capped at 85% height
        ((440, 360), (396, 306), (396, 306)),  # tiny: start and minimum shrink to fit
    ],
)
def test_fit_size_respects_the_available_screen(
    available: tuple[int, int], size: tuple[int, int], minimum: tuple[int, int]
) -> None:
    assert settings_dialog.fit_size(
        settings_dialog.PREFERRED_SIZE, settings_dialog.MINIMUM_SIZE, available
    ) == (size, minimum)


def test_window_starts_within_the_screen_and_resizes(window: SettingsWindow) -> None:
    screen = window.dialog.screen()
    assert screen is not None
    area = screen.availableGeometry()
    size = window.dialog.size()
    assert size.width() <= area.width()
    assert size.height() <= area.height()
    minimum = window.dialog.minimumSize()
    assert (minimum.width(), minimum.height()) <= (size.width(), size.height())
    window.dialog.resize(900, 800)
    assert window.dialog.size().width() == 900, "freely resizable"


def _scroll_areas(window: SettingsWindow) -> list[Any]:
    areas = []
    for i in range(window._tabs.count()):
        tab = window._tabs.widget(i)
        assert tab is not None
        area = window._scroll_areas[i]
        assert tab.isAncestorOf(area), "one scrolling page per tab, in tab order"
        areas.append(area)
    return areas


def test_clipped_tabs_show_a_more_below_button(app: Any, window: SettingsWindow) -> None:
    window.dialog.resize(window.dialog.minimumSize())
    window._tabs.setCurrentIndex(2)  # Alerts: the longest tab
    app.processEvents()
    area = _scroll_areas(window)[2]
    bar = area.verticalScrollBar()
    more = window._more_buttons[2]
    assert bar.maximum() > 0, "content is clipped at the minimum size"
    assert not more.isHidden()
    assert more.text() == settings_dialog.MORE_BELOW_TEXT
    assert more.accessibleDescription()
    more.click()
    assert bar.value() > 0, "the button scrolls down"
    bar.setValue(bar.maximum())
    app.processEvents()
    assert more.isHidden(), "hidden once you reach the bottom"


def test_no_more_below_button_when_everything_fits(app: Any, window: SettingsWindow) -> None:
    window.dialog.resize(1000, 1000)
    for index, more in enumerate(window._more_buttons):
        window._tabs.setCurrentIndex(index)
        app.processEvents()
        assert more.isHidden(), index


def test_tabs_never_scroll_sideways(app: Any, window: SettingsWindow) -> None:
    window.dialog.resize(window.dialog.minimumSize())
    for index, area in enumerate(_scroll_areas(window)):
        window._tabs.setCurrentIndex(index)
        app.processEvents()
        assert area.horizontalScrollBarPolicy() == qt.Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        page = area.widget()
        assert page.width() <= area.viewport().width(), index


def test_tabs_use_the_native_style_with_a_gap_below_the_switch(
    app: Any, window: SettingsWindow
) -> None:
    """Document mode makes the selected tab hard to see on macOS (Phase 4.1 feedback)."""
    assert not window._tabs.documentMode()
    app.processEvents()
    switch_bottom = window._enabled.geometry().bottom()
    tabs_top = window._tabs.geometry().top()
    assert tabs_top - switch_bottom >= settings_dialog.SWITCH_GAP


def test_headings_are_bold_and_notes_secondary(window: SettingsWindow) -> None:
    base = window.dialog.font()
    labels = _labels(window)
    headings = [lbl for lbl in labels if lbl.accessibleName().endswith(" section")]
    assert {h.text() for h in headings} == {
        "Personality",
        "Examples",
        "Your messages",
        "Inactivity",
        "Switching away",
        "Delivery",
        "Phone companion",
        "Timing",
        "Focus Report",
        "Learned timings",
        "Where it's stored",
    }
    for heading in headings:
        assert heading.font().bold()
    notes = [lbl for lbl in labels if lbl.font().pointSizeF() < base.pointSizeF()]
    assert notes, "descriptions use a secondary size"
    for note in notes:
        assert not note.font().bold()
        assert note.wordWrap()


def test_adaptive_description_is_short_with_details_in_tooltip(window: SettingsWindow) -> None:
    note_texts = [lbl.text() for lbl in _labels(window)]
    assert settings_dialog.ADAPTIVE_NOTE in note_texts
    assert not any("median" in text for text in note_texts), "algorithm not in visible text"
    assert "median" in window._adaptive.toolTip()
    assert window._adaptive.accessibleDescription() == window._adaptive.toolTip()


def test_key_controls_explain_themselves(window: SettingsWindow) -> None:
    for widget in (
        window._enabled,
        window._adaptive,
        window._threshold,
        window._focus,
        window._grace,
        window._interventions,
        window._visual,
        window._system,
        window._voice,
        window._cooldown,
        window._reminders,
        window._escalation,
    ):
        assert widget.toolTip(), widget
        assert widget.accessibleDescription() == widget.toolTip(), widget
    assert "Experimental" in window._system.toolTip()


def test_spin_boxes_keep_a_consistent_size(app: Any, window: SettingsWindow) -> None:
    window.dialog.resize(1000, 800)
    for index in range(window._tabs.count()):  # as you'd see them: each tab laid out
        window._tabs.setCurrentIndex(index)
        app.processEvents()
    boxes = [window._threshold, window._grace, window._cooldown, window._interval]
    widths = {box.width() for box in boxes}
    assert len(widths) == 1, "aligned and equally wide"
    assert next(iter(widths)) < 300, "they don't stretch with the window"


def test_dependent_labels_grey_out_with_their_controls(window: SettingsWindow) -> None:
    window._voice.setChecked(False)
    assert not window._volume_label.isEnabled()
    assert not window._volume_value.isEnabled()
    window._voice.setChecked(True)
    assert window._volume_label.isEnabled()
    window._reminders.setChecked(False)
    assert not window._every_label.isEnabled()
    window._reminders.setChecked(True)
    assert window._every_label.isEnabled()


def test_custom_categories_show_counts(window: SettingsWindow) -> None:
    window._category.setCurrentIndex(1)  # Inactivity
    window._add_custom()
    item = window._custom_list.item(0)
    assert item is not None
    item.setText("Eyes up.")
    assert window._category.itemText(1) == "Inactivity (1)"
    assert window._category.itemText(0) == "Any distraction"


def test_privacy_tab_lists_every_point(window: SettingsWindow) -> None:
    texts = {lbl.text() for lbl in _labels(window)}
    for title, body in PRIVACY_POINTS:
        assert title in texts
        assert body in texts


def test_layout_still_works_in_a_dark_palette(app: Any, store: Store) -> None:
    original = app.palette()
    dark = qt.QPalette(original)
    for role, value in (
        (qt.QPalette.ColorRole.Window, 0x2C2C2C),
        (qt.QPalette.ColorRole.WindowText, 0xEEEEEE),
        (qt.QPalette.ColorRole.Base, 0x1E1E1E),
        (qt.QPalette.ColorRole.Text, 0xEEEEEE),
    ):
        dark.setColor(role, qt.QColor(value))
    app.setPalette(dark)
    try:
        win = SettingsWindow(None, _hooks(store))
        win.show()
        window_color = win.dialog.palette().window().color().lightness()
        text_color = win._personality_note.palette().windowText().color().lightness()
        assert window_color < 100
        assert text_color > 200, "notes keep the theme's text color (readable contrast)"
        win.close()
    finally:
        app.setPalette(original)


# -- Your data tab (Phase 5) -------------------------------------------------------------------


class DataRecorder:
    def __init__(self, stored: bool = True) -> None:
        from pathlib import Path

        from anki_bully.core.adaptive import TimingHistory
        from anki_bully.core.report import learning_summary
        from anki_bully.integration.analytics import DataStatus

        self.calls: list[str] = []
        self.history = TimingHistory()
        self.status_value: DataStatus | None = DataStatus(
            True, False, Path("/data/profile"), stored, False
        )
        self._learning = learning_summary
        self.exported: list[Any] = []

    def hooks(self) -> Any:
        from anki_bully.integration.addon import DataHooks

        return DataHooks(
            status=lambda: self.status_value,
            learning=lambda: self._learning(
                self.history, adaptive_on=True, fixed_threshold=60.0, saved=False
            ),
            open_report=lambda: self.calls.append("report"),
            export_csv=self._export,
            delete_analytics=lambda: self._call("delete"),
            reset_timings=lambda: self._call("reset"),
        )

    def _call(self, name: str) -> bool:
        self.calls.append(name)
        return True

    def _export(self, path: Any) -> int:
        self.exported.append(path)
        return 3


def _data_window(store: Store, recorder: DataRecorder) -> SettingsWindow:
    hooks = SettingsHooks(
        load_config=store.load,
        save_config=store.save,
        make_previews=store.make_previews,
        on_closed=store.on_closed,
        logger=logging.getLogger("test.qt"),
        data=recorder.hooks(),
    )
    win = SettingsWindow(None, hooks)
    win.show()
    return win


def test_data_settings_are_opt_in_and_saved_with_the_rest(app: Any, store: Store) -> None:
    win = _data_window(store, DataRecorder())
    try:
        assert not win._analytics.isChecked(), "off by default"
        assert not win._persist.isChecked(), "off by default"
        win._analytics.setChecked(True)
        assert store.saved == [], "applies on Save, like every other setting"
        win._persist.setChecked(True)
        assert win.save()
        assert store.saved[-1]["analytics_enabled"] is True
        assert store.saved[-1]["persist_adaptive_history"] is True
        assert store.saved[-1]["future"] == [1, 2]
    finally:
        win.close()


def test_data_actions_ask_first_and_report_back(
    app: Any, store: Store, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from anki_bully.integration import data_actions

    recorder = DataRecorder()
    answers = iter([False, True, True])
    monkeypatch.setattr(data_actions, "ask", lambda *_args: next(answers))
    monkeypatch.setattr(data_actions, "choose_export_path", lambda _parent: tmp_path / "focus")
    win = _data_window(store, recorder)
    try:
        win._delete.click()
        assert recorder.calls == [], "cancelled"
        win._delete.click()
        assert recorder.calls == ["delete"]
        assert "deleted" in win._status.text()
        win._reset_timings.click()
        assert recorder.calls == ["delete", "reset"]
        win._export.click()
        assert recorder.exported == [tmp_path / "focus"], "exactly the file the user approved"
        assert win._status.text() == "Exported 3 sessions to focus."
        win._open_report.click()
        assert recorder.calls[-1] == "report"
    finally:
        win.close()


def test_data_tab_shows_location_and_learning(app: Any, store: Store) -> None:
    from pathlib import Path

    from anki_bully.core.common import ReviewPhase

    recorder = DataRecorder(stored=False)
    for _ in range(25):
        recorder.history.add(ReviewPhase.QUESTION, 8.0)
    win = _data_window(store, recorder)
    try:
        assert win._location.text() == str(Path("/data/profile"))
        assert not win._export.isEnabled(), "nothing to export yet"
        assert not win._delete.isEnabled()
        assert "Questions: learned (25 timings)" in win._learning.text()
        assert "Answers: 0 of 20 timings" in win._learning.text()
        recorder.status_value = None
        win._refresh_data_status()
        assert "Open a profile" in win._location.text()
    finally:
        win.close()


def test_data_tab_without_data_hooks_is_inert(window: SettingsWindow) -> None:
    assert not window._export.isEnabled()
    assert not window._reset_timings.isEnabled()
    assert window._location.text() == "Not available."


def test_the_save_dialog_adds_the_csv_suffix_itself(
    app: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    """The add-on never renames the chosen file (macOS only lets it write that one)."""
    from anki_bully.integration import data_actions

    def accept(dialog: Any) -> Any:
        dialog.setOption(qt.QFileDialog.Option.DontUseNativeDialog, True)
        assert dialog.acceptMode() == qt.QFileDialog.AcceptMode.AcceptSave
        assert dialog.defaultSuffix() == "csv"
        dialog.selectFile(str(tmp_path / "my focus"))
        return qt.QDialog.DialogCode.Accepted

    monkeypatch.setattr(qt.QFileDialog, "exec", accept)
    chosen = data_actions._choose_export_path(None)
    assert chosen == tmp_path / "my focus.csv"
    monkeypatch.setattr(qt.QFileDialog, "exec", lambda _d: qt.QDialog.DialogCode.Rejected)
    assert data_actions._choose_export_path(None) is None


def test_slow_and_failed_actions_say_so_and_never_leave_stale_messages(
    app: Any, store: Store, monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from anki_bully.core.storage import StorageError
    from anki_bully.integration import data_actions

    recorder = DataRecorder()
    outcomes: list[Any] = [
        StorageError("can't write the export (PermissionError)"),
        None,  # still running in the background
        3,
    ]

    def export(_path: Any) -> int | None:
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome  # type: ignore[no-any-return]

    monkeypatch.setattr(recorder, "_export", export)
    paths: list[Any] = [tmp_path / "a.csv", tmp_path / "a.csv", None, tmp_path / "a.csv"]
    monkeypatch.setattr(data_actions, "choose_export_path", lambda _p: paths.pop(0))
    win = _data_window(store, recorder)
    try:
        win._export.click()
        assert win._status.text() == (
            "Export failed: can't write the export (PermissionError). "
            "Details are in the add-on log."
        )
        win._export.click()
        assert win._status.text().startswith("Still saving a.csv."), "slow isn't failed"
        win._export.click()  # cancelled
        assert win._status.text() == "", "an earlier result never lingers"
        win._export.click()
        assert win._status.text() == "Exported 3 sessions to a.csv."
    finally:
        win.close()


def test_labels_showing_outside_text_never_render_html(app: Any, store: Store) -> None:
    """File names, paths and hand-edited config values are shown as plain text."""
    store.raw = {**EVERY_OPTION, "personality": "<b>bold</b>"}
    win = _data_window(store, DataRecorder())
    try:
        banner = [w for w in qt_layout.laid_out(win._load_banner, hidden=True)]
        banner_labels = [w for w in banner if isinstance(w, qt.QLabel)]
        assert banner_labels
        for label in (win._status, win._location, *banner_labels):
            if label.text():
                assert label.textFormat() == qt.Qt.TextFormat.PlainText
        assert "<b>bold</b>" in banner_labels[-1].text()
    finally:
        win.close()


# -- Larger text (Windows CI found this; also large system fonts) ----------------------------------


@pytest.fixture
def large_text(app: Any) -> Iterator[None]:
    """Text about 1.6x larger, like Windows (96+ DPI) or a large system font size."""
    original = qt.QFont(app.font())
    bigger = qt.QFont(original)
    bigger.setPointSizeF(original.pointSizeF() * 1.6)
    app.setFont(bigger)
    yield
    app.setFont(original)


ALERTS_TAB = 2


def _each_tab(app: Any, win: SettingsWindow) -> Iterator[tuple[int, Any]]:
    areas = _scroll_areas(win)
    assert len(areas) == win._tabs.count()
    for index in range(win._tabs.count()):
        win._tabs.setCurrentIndex(index)
        app.processEvents()
        app.processEvents()  # rows rearrange, then the page settles
        yield index, areas[index]


def test_no_tab_is_clipped_at_the_minimum_size_with_large_text(
    app: Any, store: Store, large_text: None
) -> None:
    """Long labels wrap and rows stack, so nothing is cut off out of reach (Windows CI:
    a fixed 420 px minimum cut the Personality tab off at 572 px, then 859 px)."""
    win = SettingsWindow(None, _hooks(store))
    win.show()
    try:
        win.dialog.resize(win.dialog.minimumSize())
        rearranged = []
        for index, area in _each_tab(app, win):
            assert qt_layout.clipped(area) == [], index
            page = area.widget()
            assert page is not None
            rearranged += qt_layout.rearranged(page)
        assert rearranged, "large text at the minimum size wraps or stacks something"
    finally:
        win.close()


def test_the_minimum_width_stays_compact_with_normal_text(window: SettingsWindow) -> None:
    screen = window.dialog.screen()
    assert screen is not None
    cap = int(screen.availableGeometry().width() * settings_dialog.SCREEN_FRACTION[0])
    assert window.dialog.minimumWidth() <= max(settings_dialog.MINIMUM_SIZE[0], cap)
    # Rows stack and labels wrap rather than widening the window, so it is never
    # forced wider than the size it opens at.
    assert window.dialog.minimumWidth() < settings_dialog.PREFERRED_SIZE[0]


def test_rows_stay_side_by_side_when_there_is_room(app: Any, window: SettingsWindow) -> None:
    """The compact layout is kept whenever it fits: nothing wraps in a wide window."""
    window.dialog.resize(1400, 900)
    for index, area in _each_tab(app, window):
        page = area.widget()
        assert page is not None
        assert qt_layout.rearranged(page) == [], index
        assert qt_layout.clipped(area) == [], index


@pytest.mark.parametrize("scale", [1.0, 1.6])
def test_repeated_resizing_never_clips(app: Any, store: Store, scale: float) -> None:
    original = qt.QFont(app.font())
    bigger = qt.QFont(original)
    bigger.setPointSizeF(original.pointSizeF() * scale)
    app.setFont(bigger)
    win = SettingsWindow(None, _hooks(store))
    win.show()
    try:
        minimum = win.dialog.minimumWidth()
        for width in (minimum, 1400, minimum + 40, 700, minimum, 520, 1400, minimum):
            win.dialog.resize(max(width, minimum), 700)
            for index, area in _each_tab(app, win):
                assert qt_layout.clipped(area) == [], (width, index)
        win.dialog.resize(1400, 900)
        for index, area in _each_tab(app, win):
            page = area.widget()
            assert page is not None
            assert not [r for r in qt_layout.rearranged(page) if r.startswith("stacked")], index
    finally:
        win.close()
        app.setFont(original)


@pytest.mark.parametrize("style_name", qt_layout.offscreen_styles())
def test_every_qt_style_fits_large_text_at_the_minimum_size(
    app: Any, store: Store, large_text: None, style_name: str
) -> None:
    """Fusion and Windows (and on Linux, any native style) fit without clipping."""
    previous = app.style().name()
    app.setStyle(style_name)
    win = SettingsWindow(None, _hooks(store))
    win.show()
    try:
        win.dialog.resize(win.dialog.minimumSize())
        for index, area in _each_tab(app, win):
            assert qt_layout.clipped(area) == [], (style_name, index)
    finally:
        win.close()
        app.setStyle(previous)


def test_wrap_check_box_wraps_when_narrow_and_stays_native_otherwise(app: Any) -> None:
    from anki_bully.integration.layout import WrapCheckBox

    box = WrapCheckBox("&OS notifications when Anki is in the background")
    natural = box.sizeHint()
    box.resize(natural)
    assert not box.wrapped, "an ordinary check box at its natural width"
    assert box.heightForWidth(natural.width()) == natural.height()
    narrow = box.minimumSizeHint().width()
    assert narrow < natural.width() // 2, "only the longest word must fit"
    box.resize(narrow, box.heightForWidth(narrow))
    assert box.wrapped
    assert box.height() > natural.height(), "taller: the label wrapped"
    assert box.text() == "&OS notifications when Anki is in the background"
    assert box.hitButton(qt.QPoint(narrow - 2, box.height() - 2)), "the whole label toggles"
    box.click()
    assert box.isChecked()
    box.grab()  # paints the wrapped form without errors
    box.setEnabled(False)
    box.grab()
    box.deleteLater()


def test_reflow_stacks_only_when_the_row_does_not_fit(app: Any) -> None:
    from anki_bully.integration.layout import Reflow

    label = qt.QLabel("A fairly long label:")
    combo = qt.QComboBox()
    combo.addItems(["First choice", "A much longer second choice"])
    button = qt.QPushButton("Button")
    row = Reflow([label, combo, button], stretch=(0, 1, 0))
    row.show()
    wide = sum(w.sizeHint().width() for w in (label, combo, button)) + 40
    row.resize(wide, row.sizeHint().height())
    app.processEvents()
    assert not row.stacked
    tops = [w.y() for w in (label, combo, button)]
    assert max(tops) < min(w.y() + w.height() for w in (label, combo, button)), "one row"
    widest = max(w.minimumSizeHint().width() for w in (label, combo, button))
    assert row.minimumSizeHint().width() <= max(widest, combo.minimumWidth()) + 1
    row.resize(row.minimumSizeHint().width(), 200)
    app.processEvents()
    assert row.stacked
    assert label.y() < combo.y() < button.y()
    assert max(w.x() + w.width() for w in (label, combo, button)) <= row.width()
    row.resize(wide, 200)
    app.processEvents()
    assert not row.stacked, "side by side again once there is room"
    row.close()
    row.deleteLater()


def test_an_indented_reflow_counts_its_indent(app: Any) -> None:
    """Windows CI (Phase 5.2B): the voice row is indented with the row's own contents
    margins, which the row's widths left out, so at the minimum size its combo box was
    squeezed by exactly the indent ("QComboBox squeezed to 542 < 562")."""
    from anki_bully.integration.layout import Reflow

    label = qt.QLabel("Voice type:")
    combo = qt.QComboBox()
    combo.addItems(["A long choice that sets the combo box's minimum", "Short"])
    row = Reflow([label, combo])
    indent = 37
    row.setContentsMargins(indent, 3, 0, 5)
    row.show()
    cells = (label, combo)

    def squeezed() -> list[str]:
        return [
            type(w).__name__
            for w in cells
            if w.width() < qt.QWidgetItem(w).minimumSize().width()
            or w.x() + w.width() > row.width()
        ]

    widest = max(qt.QWidgetItem(w).minimumSize().width() for w in cells)
    assert row.minimumSizeHint().width() == widest + indent
    row.resize(row.minimumSizeHint().width(), row.minimumSizeHint().height() + 100)
    app.processEvents()
    assert row.stacked
    assert squeezed() == []
    assert min(w.x() for w in cells) >= indent, "the indent is kept"
    side_by_side = sum(w.sizeHint().width() for w in cells) + row._grid.horizontalSpacing()
    row.resize(side_by_side + indent - 1, 200)  # fits without the indent, not with it
    app.processEvents()
    assert row.stacked, "stacks rather than squeezing a cell into the indent"
    assert squeezed() == []
    row.resize(side_by_side + indent, 200)
    app.processEvents()
    assert not row.stacked
    assert squeezed() == []
    row.close()
    row.deleteLater()


@pytest.mark.parametrize("scale", [2.4, 2.8])
def test_the_alerts_tab_fits_very_large_text(app: Any, store: Store, scale: float) -> None:
    """Text this large widens the voice combo box past the minimum window here, as
    Windows' fonts did at 1.6x: the indented voice row must still fit."""
    original = qt.QFont(app.font())
    bigger = qt.QFont(original)
    bigger.setPointSizeF(original.pointSizeF() * scale)
    app.setFont(bigger)
    win = SettingsWindow(None, _hooks(store))
    win.show()
    try:
        win.dialog.resize(win.dialog.minimumSize())
        for index, area in _each_tab(app, win):
            if index == ALERTS_TAB:
                assert qt_layout.clipped(area) == []
                combo = win._voice_type
                assert combo.width() >= combo.minimumSizeHint().width()
    finally:
        win.close()
        app.setFont(original)


def _report_window() -> Any:
    from anki_bully.integration.report_window import ReportWindow
    from tests.test_report_qt import Source

    return ReportWindow(None, Source().hooks())


@pytest.mark.parametrize("kind", ["settings", "report"])
def test_windows_keep_only_qt_objects_they_created(app: Any, store: Store, kind: str) -> None:
    """Linux CI crashed building a settings window: ``findChildren(QPushButton)``
    returned the kept wrapper of an earlier window's Save button for a QTabBar now
    at the same address. PyQt can't tell when Qt deletes an object Qt created (a
    button box's standard buttons), so windows never keep such objects."""
    window = SettingsWindow(None, _hooks(store)) if kind == "settings" else _report_window()
    window.show()
    try:
        kept = qt_layout.kept_qt_objects(window)
        assert kept, "the check sees the window's widgets"
        made_by_qt = [type(obj).__name__ for obj in kept if not qt_layout.sip.ispycreated(obj)]
        assert made_by_qt == []
    finally:
        window.close()


@pytest.mark.parametrize("kind", ["settings", "report"])
def test_a_destroyed_window_holds_no_qt_objects(app: Any, store: Store, kind: str) -> None:
    """A window object can outlive its dialog (Qt deletes the dialog; Python frees
    the object whenever it collects garbage). By then it must hold no Qt objects,
    and nothing reachable from it may be a wrapper of a deleted widget."""
    window = SettingsWindow(None, _hooks(store)) if kind == "settings" else _report_window()
    import weakref

    areas = [weakref.ref(area) for area in qt_layout.scroll_areas(window)]
    assert areas
    qt_layout.open_use_and_close(app, window, settle_after=False)  # kept, like garbage
    app.processEvents()
    app.sendPostedEvents(None, qt.QEvent.Type.DeferredDelete.value)  # Qt deletes the dialog
    assert [ref() for ref in areas] == [None] * len(areas), "nothing keeps a deleted area"
    assert qt_layout.kept_qt_objects(window) == []
    qt_layout.settle(app)
    assert qt_layout.stale_wrappers(window) == []


def test_repeated_construction_and_destruction(app: Any, store: Store) -> None:
    """Many windows opened, used and closed, with Qt's deferred deletes and Python's
    garbage collection both running in between: no window ever sees a wrapper of the
    wrong type (the mechanism of the Linux CI crash)."""
    import gc

    kept = []
    for round_ in range(25):
        if round_ % 4 == 3:
            report = _report_window()
            assert qt_layout.mistyped_children(report.dialog) == [], round_
            qt_layout.open_use_and_close(app, report)
            kept.append(report)
        win = SettingsWindow(None, _hooks(store))
        assert qt_layout.mistyped_children(win.dialog) == [], round_
        win.show()
        win._tabs.setCurrentIndex(round_ % win._tabs.count())
        win.dialog.resize(win.dialog.minimumSize() if round_ % 2 else qt.QSize(900, 700))
        app.processEvents()
        win.close()
        if round_ % 3 == 0:
            gc.collect()
        else:
            kept.append(win)  # outlives its dialog, like an uncollected window
        qt_layout.settle(app)
    assert all(qt_layout.stale_wrappers(win) == [] for win in kept)
    gc.collect()


# -- Natural voice (Phase 5.2B) --------------------------------------------------------------------


def test_voice_choice_defaults_to_the_system_voice_and_saves(
    window: SettingsWindow, store: Store
) -> None:
    combo = window._voice_type
    assert [combo.itemText(i) for i in range(combo.count())] == [
        "Natural voice (AI-generated)",
        "System voice",
    ]
    assert combo.currentData() == "system"
    assert window._voice_note.text() == "Your computer's built-in voice reads every message."
    combo.setCurrentIndex(combo.findData("natural"))
    assert window.session.draft.voice_type.value == "natural"
    assert window._voice_note.text().startswith("Natural voice unavailable: ")
    assert "system voice is used" in window._voice_note.text()
    assert window.save()
    assert store.saved[-1]["voice_type"] == "natural"


def test_voice_note_explains_coverage_and_discloses_ai(app: Any, store: Store) -> None:
    from anki_bully.core.voice import NaturalVoiceStatus

    store.raw = {**(store.raw or {}), "voice_type": "natural", "voice_interventions": True}
    store.speaker.natural = NaturalVoiceStatus(
        True, voice="V", status="private-prototype", recorded=14, total=228
    )
    win = SettingsWindow(None, _hooks(store))
    try:
        note = win._voice_note.text()
        assert note.startswith("AI-generated voice; 14 of 228 messages are recorded.")
        assert "your own messages, use the system voice" in note
        tip = win._voice_type.toolTip()
        assert "AI-generated" in tip
        assert "Chatterbox Turbo" in tip
        assert "private development recordings" in tip
        assert win._voice_type.accessibleDescription() == tip
    finally:
        win.close()


def test_voice_controls_follow_the_voice_switch(window: SettingsWindow) -> None:
    window._voice.setChecked(False)
    for widget in (window._voice_type, window._voice_type_label, window._voice_note):
        assert not widget.isEnabled()
    window._voice.setChecked(True)
    for widget in (window._voice_type, window._voice_type_label, window._voice_note):
        assert widget.isEnabled()
    assert window._voice_type_label.buddy() is window._voice_type


def test_natural_preview_offers_every_message_of_the_kind(
    window: SettingsWindow, store: Store
) -> None:
    window._voice_type.setCurrentIndex(window._voice_type.findData("natural"))
    store.speaker.natural = store.speaker.natural.__class__(
        True, recorded=1, total=228, status="approved"
    )
    from anki_bully.core.messages import MESSAGES

    kind = window._preview_kind_value()
    only = MESSAGES[window.session.draft.personality][kind][11]
    store.speaker.recorded = {only}
    window._test_voice()
    assert store.speaker.voice_types[-1] is not None
    assert store.speaker.voice_types[-1].value == "natural"
    assert store.speaker.calls[-1][0] == only, "the recorded one was chosen"
    assert window._status.text() == "Playing the natural voice at 80% volume."
