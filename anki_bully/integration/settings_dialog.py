"""The native Qt settings window (Tools → Anki Bully → Settings…).

Only imported inside Anki (and by Qt tests). All rules live elsewhere: the
draft, validation, serialization and conflict detection in
:class:`~..core.settings.SettingsSession`, message samples from the real
library through :class:`~..core.settings.MessagePreview`, and previews in
:class:`~.previews.PreviewService`. This module only lays out native widgets
and binds them to that model.

Design notes:

- Non-modal, so Anki stays usable. While it's the active window, detection
  pauses as for any Anki dialog.
- **Theme.** Native widgets only; no colors, palettes or style sheets are
  set, so Anki's light and dark themes apply unchanged. Hierarchy comes from
  fonts derived from the dialog's own font: section headings are bold,
  descriptions slightly smaller. Warnings use the standard warning icon.
- **Compact but readable.** Sections are headings with tight, consistent
  spacing (:data:`SPACING`) instead of macOS group boxes, which add a lot of
  padding. Short descriptions stay visible; details (e.g. the adaptive
  algorithm) live in tooltips, which are also set as accessible
  descriptions so screen readers get them.
- **Size.** The window starts at a practical size that fits the screen's
  available area (:func:`fit_size`) and can be resized freely. Each tab
  scrolls vertically (never horizontally); when content continues below the
  fold, a "More below" button appears at the bottom of the tab and scrolls
  down, so clipped controls are discoverable.
- **Keyboard.** Every control has a mnemonic or a labelled buddy. Save is
  the only auto-default button, so Enter saves; Esc cancels.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqt.qt import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFont,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QStyle,
    Qt,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.config import NUMBER_RANGES
from ..core.distraction import DistractionKind
from ..core.messages import MAX_CUSTOM_MESSAGE_LENGTH, MAX_CUSTOM_MESSAGES_PER_KEY, Personality
from ..core.settings import (
    CUSTOM_CATEGORY_LABELS,
    PERSONALITY_INFO,
    PRIVACY_POINTS,
    MessagePreview,
    SettingsSession,
)

if TYPE_CHECKING:
    from .addon import SettingsHooks

WINDOW_TITLE = "Anki Bully Settings"
PREVIEW_COUNT = 3
PREVIEW_KINDS = (
    (DistractionKind.INACTIVITY, "Inactivity"),
    (DistractionKind.FOCUS_LOSS, "Switching away"),
)
NEW_MESSAGE_TEXT = "New message"

PREFERRED_SIZE = (600, 580)
MINIMUM_SIZE = (420, 340)
SCREEN_FRACTION = (0.9, 0.85)
"""Never start larger than this share of the screen's available area."""
SPACING = 6
"""Between controls within a section."""
SECTION_GAP = 14
"""Before each section heading."""
SWITCH_GAP = 8
"""Between the master switch (and any banners) and the tabs."""
PAGE_MARGINS = (12, 10, 12, 8)
NOTE_SCALE = 0.92
"""Descriptions are this much smaller than the dialog font (never a color change)."""
MORE_BELOW_TEXT = "More below ↓"

ADAPTIVE_NOTE = (
    "Automatically learns how long you usually spend on questions and answers. Until "
    "enough review history is available, Anki Bully uses your fixed threshold."
)
ADAPTIVE_DETAILS = (
    "Separately for questions and answers: median plus 3 times the scaled MAD of your last 100 "
    "clean timings, kept between 25 and 180 seconds. 20 timings are needed per side. "
    "Timings stay in memory and start over when Anki restarts or you switch profiles."
)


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


class SettingsWindow:
    def __init__(self, parent: Any, hooks: SettingsHooks) -> None:
        self._hooks = hooks
        self._session = SettingsSession(hooks.load_config())
        self._open = True
        self._updating = False
        self._preview: MessagePreview | None = None
        self._sample_texts: list[str] = []
        self._more_buttons: list[QToolButton] = []

        dialog = QDialog(parent)
        self._dialog = dialog
        dialog.setWindowTitle(WINDOW_TITLE)
        dialog.setModal(False)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setSizeGripEnabled(True)
        self._apply_size()
        dialog.finished.connect(self._on_finished)
        self._previews = hooks.make_previews(dialog)

        self._heading_font = QFont(dialog.font())
        self._heading_font.setBold(True)
        self._note_font = QFont(dialog.font())
        if self._note_font.pointSizeF() > 0:
            self._note_font.setPointSizeF(self._note_font.pointSizeF() * NOTE_SCALE)
        style = dialog.style()
        self._indent = (
            style.pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth)
            + style.pixelMetric(QStyle.PixelMetric.PM_CheckBoxLabelSpacing)
            if style is not None
            else 20
        )

        layout = QVBoxLayout(dialog)
        layout.setSpacing(SPACING)
        self._enabled = QCheckBox("&Enable Anki Bully")
        self._tip(
            self._enabled,
            "Master switch. When off, nothing is tracked and no hooks or timers run.",
        )
        self._enabled.toggled.connect(lambda on: self._set(enabled=on))
        layout.addWidget(self._enabled)

        self._load_banner = self._banner(
            "Some stored settings were invalid and are shown with their defaults: "
            + " ".join(self._session.load_warnings)
        )
        self._load_banner.setVisible(bool(self._session.load_warnings))
        layout.addWidget(self._load_banner)

        self._external_banner = QWidget()
        external_row = QHBoxLayout(self._external_banner)
        external_row.setContentsMargins(0, 0, 0, 0)
        external_row.addWidget(
            self._banner("These settings were changed elsewhere after this window opened."), 1
        )
        reload_button = QPushButton("&Reload")
        reload_button.clicked.connect(lambda _checked=False: self._reload())
        external_row.addWidget(reload_button)
        self._external_banner.setVisible(False)
        layout.addWidget(self._external_banner)

        layout.addSpacing(SWITCH_GAP)
        # Not document mode: on macOS that draws flat tabs whose selection is hard to
        # see. The default mode uses the style's own segmented, theme-aware tabs.
        self._tabs = QTabWidget()
        self._tabs.addTab(self._scroll(self._personality_tab()), "&Personality")
        self._tabs.addTab(self._scroll(self._detection_tab()), "&Detection")
        self._tabs.addTab(self._scroll(self._alerts_tab()), "&Alerts")
        self._tabs.addTab(self._scroll(self._privacy_tab()), "Pri&vacy")
        layout.addWidget(self._tabs, 1)

        self._status = QLabel()
        self._status.setWordWrap(True)
        self._status.setAccessibleName("Status")
        self._status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._status)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel
            | QDialogButtonBox.StandardButton.RestoreDefaults
        )
        save = buttons.button(QDialogButtonBox.StandardButton.Save)
        if save is not None:
            save.setDefault(True)
            save.clicked.connect(lambda _checked=False: self.save())
        cancel = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if cancel is not None:
            cancel.clicked.connect(lambda _checked=False: dialog.reject())
        defaults = buttons.button(QDialogButtonBox.StandardButton.RestoreDefaults)
        if defaults is not None:
            self._tip(defaults, "Resets the form to the defaults. Nothing changes until you Save.")
            defaults.clicked.connect(lambda _checked=False: self.restore_defaults())
        layout.addWidget(buttons)
        self._save_button = save
        # Enter means Save: no other push button may become the default when focused.
        for push in dialog.findChildren(QPushButton):
            push.setAutoDefault(push is save)

        self._refresh()

    # -- Window lifecycle (used by addon.py) ------------------------------------------------

    @property
    def is_open(self) -> bool:
        return self._open

    @property
    def dialog(self) -> QDialog:
        return self._dialog

    @property
    def session(self) -> SettingsSession:
        return self._session

    @property
    def sample_texts(self) -> list[str]:
        """The example messages currently shown."""
        return list(self._sample_texts)

    def show(self) -> None:
        self._dialog.show()
        if self._save_button is not None:
            self._save_button.setDefault(True)

    def bring_to_front(self) -> None:
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()

    def close(self) -> None:
        if self._open:
            self._dialog.reject()

    def config_changed_externally(self) -> None:
        if self._session.changed_externally(self._hooks.load_config()):
            self._external_banner.setVisible(True)

    # -- Buttons -----------------------------------------------------------------------------

    def save(self) -> bool:
        problems = self._session.problems()
        if problems:
            self._show_status("Can't save yet: " + " ".join(problems))
            self._tabs.setCurrentIndex(0)
            return False
        current = self._hooks.load_config()
        if self._session.changed_externally(current):
            choice = self._ask_conflict()
            if choice == "reload":
                self._reload()
                return False
            if choice == "cancel":
                return False
        elif not self._session.modified:
            self._dialog.accept()  # nothing to write: no restart, no reset
            return True
        try:
            self._hooks.save_config(self._session.build_raw())
        except Exception as exc:
            self._hooks.logger.warning("Saving settings failed (%s).", type(exc).__name__)
            self._show_status("Saving failed. See the add-on log.")
            return False
        self._dialog.accept()
        return True

    def restore_defaults(self) -> None:
        self._session.restore_defaults()
        self._refresh()
        self._show_status("Defaults restored. Click Save to apply them, or Cancel to keep yours.")

    def _reload(self) -> None:
        self._session = SettingsSession(self._hooks.load_config())
        self._external_banner.setVisible(False)
        self._load_banner.setVisible(bool(self._session.load_warnings))
        self._refresh()
        self._show_status("Reloaded the stored settings.")

    def _ask_conflict(self) -> str:
        box = QMessageBox(self._dialog)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(WINDOW_TITLE)
        box.setText("The settings were changed elsewhere since this window opened.")
        box.setInformativeText(
            "Save your changes anyway (replacing those changes), or reload the stored "
            "settings and discard yours?"
        )
        overwrite = box.addButton("&Save mine", QMessageBox.ButtonRole.AcceptRole)
        reload = box.addButton("&Reload", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is overwrite:
            return "overwrite"
        if clicked is reload:
            return "reload"
        return "cancel"

    def _on_finished(self, _result: int) -> None:
        if not self._open:
            return
        self._open = False
        self._previews.stop()
        self._hooks.on_closed()

    # -- Tabs ----------------------------------------------------------------------------------

    def _personality_tab(self) -> QWidget:
        page, layout = self._page()

        body = self._section(layout, "Personality", first=True)
        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACING * 3)
        grid.setVerticalSpacing(SPACING)
        self._personality_group = QButtonGroup(page)
        self._personality_buttons: dict[Personality, QRadioButton] = {}
        for index, (personality, info) in enumerate(PERSONALITY_INFO.items()):
            title = f"&{info.title}" + (f" {info.tag}" if info.tag else "")
            button = QRadioButton(title)
            details = info.summary + (f" Warning: {info.warning}" if info.warning else "")
            self._tip(button, details)
            self._personality_group.addButton(button)
            self._personality_buttons[personality] = button
            button.toggled.connect(lambda on, p=personality: self._on_personality(on, p))
            grid.addWidget(button, index // 2, index % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        body.addLayout(grid)
        self._personality_note = self._note("")
        self._personality_note.setTextFormat(Qt.TextFormat.RichText)
        body.addWidget(self._personality_note)

        body = self._section(layout, "Examples")
        row = QHBoxLayout()
        row.setSpacing(SPACING)
        kind_label = QLabel("Sho&w examples for:")
        self._preview_kind = QComboBox()
        for kind, label in PREVIEW_KINDS:
            self._preview_kind.addItem(label, kind.value)
        kind_label.setBuddy(self._preview_kind)
        self._preview_kind.currentIndexChanged.connect(lambda _i: self._new_samples())
        row.addWidget(kind_label)
        row.addWidget(self._preview_kind, 1)
        more = QPushButton("Show &more")
        self._tip(more, "Show other messages from the same personality.")
        more.clicked.connect(lambda _checked=False: self._new_samples())
        row.addWidget(more)
        body.addLayout(row)
        self._samples = QLabel()
        self._samples.setWordWrap(True)
        self._samples.setTextFormat(Qt.TextFormat.RichText)
        self._samples.setAccessibleName("Example messages")
        self._samples.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        body.addWidget(self._samples)

        body = self._section(layout, "Your messages", stretch=1)
        body.addWidget(
            self._note(
                "Mixed into the chosen personality's messages; Custom uses only yours.",
                f"Up to {MAX_CUSTOM_MESSAGES_PER_KEY} messages per category, "
                f"{MAX_CUSTOM_MESSAGE_LENGTH} characters each. Blank entries are ignored. "
                "Double-click a message to edit it.",
            )
        )
        category_row = QHBoxLayout()
        category_row.setSpacing(SPACING)
        category_label = QLabel("Ca&tegory:")
        self._category = QComboBox()
        for key, label in CUSTOM_CATEGORY_LABELS.items():
            self._category.addItem(label, key)
        category_label.setBuddy(self._category)
        self._category.currentIndexChanged.connect(lambda _i: self._refresh_custom_list())
        category_row.addWidget(category_label)
        category_row.addWidget(self._category, 1)
        body.addLayout(category_row)
        editor = QHBoxLayout()
        editor.setSpacing(SPACING)
        self._custom_list = QListWidget()
        self._custom_list.setAccessibleName("Your messages in this category")
        self._custom_list.setWordWrap(True)
        self._custom_list.setMinimumHeight(self._custom_list.fontMetrics().height() * 4)
        # Ask only for the minimum (4 lines) but take any spare height, so the tab
        # fits at the default size and the list grows with the window.
        self._custom_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Ignored)
        self._custom_list.itemChanged.connect(self._on_custom_edited)
        editor.addWidget(self._custom_list, 1)
        side = QVBoxLayout()
        side.setSpacing(SPACING)
        add = QPushButton("A&dd")
        add.clicked.connect(lambda _checked=False: self._add_custom())
        edit = QPushButton("&Edit")
        edit.clicked.connect(lambda _checked=False: self._edit_custom())
        remove = QPushButton("Re&move")
        remove.clicked.connect(lambda _checked=False: self._remove_custom())
        for push in (add, edit, remove):
            side.addWidget(push)
        side.addStretch(1)
        editor.addLayout(side)
        body.addLayout(editor, 1)
        return page

    def _detection_tab(self) -> QWidget:
        page, layout = self._page()

        body = self._section(layout, "Inactivity", first=True)
        self._adaptive = QCheckBox("&Learn my pace automatically")
        self._tip(self._adaptive, ADAPTIVE_DETAILS)
        self._adaptive.toggled.connect(lambda on: self._set(adaptive_inactivity=on))
        body.addWidget(self._adaptive)
        body.addWidget(self._note(ADAPTIVE_NOTE, ADAPTIVE_DETAILS, indent=True))
        form = self._form(body)
        self._threshold = self._seconds_box("inactivity_threshold_seconds")
        form.addRow("&Fixed threshold:", self._threshold)
        self._tip(
            self._threshold,
            "Time without a new question, answer reveal or grade before it counts as "
            "inactivity. Used when learning is off and until enough history exists.",
        )

        body = self._section(layout, "Switching away")
        self._focus = QCheckBox("Detect when I &switch to another app")
        focus_details = (
            "Only checks whether Anki is the active application, never which app you "
            "switched to. Anki's own windows (Browse, Edit, ...) never count."
        )
        self._tip(self._focus, focus_details)
        self._focus.toggled.connect(lambda on: self._set(focus_loss_detection=on))
        body.addWidget(self._focus)
        body.addWidget(self._note("Anki's own windows never count.", focus_details, indent=True))
        form = self._form(body)
        self._grace = self._seconds_box("focus_loss_grace_seconds")
        form.addRow("&Grace period:", self._grace)
        self._tip(self._grace, "How long you can be away before it counts.")
        layout.addStretch(1)
        return page

    def _alerts_tab(self) -> QWidget:
        page, layout = self._page()
        self._interventions = QCheckBox("&Intervene when I get distracted")
        self._tip(self._interventions, "When off, distractions are only written to the log.")
        self._interventions.toggled.connect(lambda on: self._set(interventions_enabled=on))
        layout.addWidget(self._interventions)

        body = self._section(layout, "Delivery")
        self._visual = QCheckBox("Show a notice in &Anki")
        self._tip(
            self._visual,
            "A small notice over the review that never takes keyboard focus. If Anki is "
            "in the background, it waits until you come back.",
        )
        self._visual.toggled.connect(lambda on: self._set(visual_notifications=on))
        body.addWidget(self._visual)
        self._system = QCheckBox("&OS notifications when Anki is in the background")
        system_details = (
            "Experimental: verified on macOS only. Shows an Anki Bully icon in the menu "
            "bar or system tray during reviews."
        )
        self._tip(self._system, system_details)
        self._system.toggled.connect(lambda on: self._set(system_notifications=on))
        body.addWidget(self._system)
        body.addWidget(
            self._note("Experimental; verified on macOS only.", system_details, indent=True)
        )
        self._voice = QCheckBox("Read messages al&oud")
        self._tip(
            self._voice,
            "Uses your computer's built-in, offline voices. Never talks over card audio or "
            "itself. Verified on macOS only.",
        )
        self._voice.toggled.connect(lambda on: self._set(voice_interventions=on))
        body.addWidget(self._voice)
        volume_row = QHBoxLayout()
        volume_row.setSpacing(SPACING)
        volume_row.setContentsMargins(self._indent, 0, 0, 0)
        volume_label = QLabel("&Volume:")
        self._volume_label = volume_label
        self._volume = QSlider(Qt.Orientation.Horizontal)
        self._volume.setRange(0, 100)
        self._volume.setPageStep(10)
        self._volume.setAccessibleName("Voice volume")
        volume_label.setBuddy(self._volume)
        self._volume_value = QLabel()
        self._volume_value.setMinimumWidth(
            self._volume_value.fontMetrics().horizontalAdvance("100%")
        )
        self._volume_value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._volume.valueChanged.connect(self._on_volume)
        volume_row.addWidget(volume_label)
        volume_row.addWidget(self._volume, 1)
        volume_row.addWidget(self._volume_value)
        body.addLayout(volume_row)
        tests = QHBoxLayout()
        tests.setSpacing(SPACING)
        test_voice = QPushButton("Test &voice")
        test_notice = QPushButton("Test &notification")
        tests_details = (
            "Uses your current, unsaved personality and volume. Tests don't count as "
            "distractions and don't affect the cooldown."
        )
        for push in (test_voice, test_notice):
            self._tip(push, tests_details)
        test_voice.clicked.connect(lambda _checked=False: self._test_voice())
        test_notice.clicked.connect(lambda _checked=False: self._test_notification())
        tests.addWidget(test_voice)
        tests.addWidget(test_notice)
        tests.addStretch(1)
        body.addLayout(tests)

        body = self._section(layout, "Timing")
        form = self._form(body)
        self._cooldown = self._seconds_box("intervention_cooldown_seconds")
        form.addRow("&Cooldown:", self._cooldown)
        self._tip(
            self._cooldown,
            "Minimum time between messages. A distraction that starts during the cooldown "
            "gets its message when it ends, if you're still distracted.",
        )
        self._reminders = QCheckBox("&Repeat while I stay distracted")
        self._tip(
            self._reminders,
            "Sends a short reminder at this interval until you come back or review again.",
        )
        self._reminders.toggled.connect(lambda on: self._set(persistent_reminders=on))
        self._interval = self._seconds_box("reminder_interval_seconds")
        self._interval.setAccessibleName("Reminder interval")
        reminder_row = QHBoxLayout()
        reminder_row.setSpacing(SPACING)
        reminder_row.addWidget(self._reminders)
        every = QLabel("ever&y")
        self._every_label = every
        every.setBuddy(self._interval)
        reminder_row.addWidget(every)
        reminder_row.addWidget(self._interval)
        reminder_row.addStretch(1)
        form.addRow(reminder_row)
        self._escalation = QCheckBox("&Escalate after repeated distractions")
        self._tip(
            self._escalation,
            "From the second distraction in a session, messages say how many there have "
            "been. Never changes the personality.",
        )
        self._escalation.toggled.connect(lambda on: self._set(escalation=on))
        form.addRow(self._escalation)
        layout.addStretch(1)
        return page

    def _privacy_tab(self) -> QWidget:
        page, layout = self._page()
        layout.addWidget(self._note("In short: Anki Bully runs entirely on your computer."))
        grid = QGridLayout()
        grid.setHorizontalSpacing(SPACING * 2)
        grid.setVerticalSpacing(SPACING + 2)
        for row, (title, text) in enumerate(PRIVACY_POINTS):
            heading = QLabel(title)
            heading.setFont(self._heading_font)
            heading.setWordWrap(True)
            body = QLabel(text)
            body.setWordWrap(True)
            body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            heading.setBuddy(body)
            grid.addWidget(heading, row, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(body, row, 1, Qt.AlignmentFlag.AlignTop)
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 5)
        layout.addLayout(grid)
        layout.addStretch(1)
        return page

    # -- Binding -------------------------------------------------------------------------------

    def _set(self, **changes: Any) -> None:
        if self._updating:
            return
        try:
            self._session.set(**changes)
        except ValueError as exc:
            self._show_status(str(exc))
            return
        if "personality" in changes:
            self._new_samples(reset=True)
            self._update_personality_note()
        self._update_enabled_states()

    def _on_personality(self, checked: bool, personality: Personality) -> None:
        if checked:
            self._set(personality=personality.value)

    def _refresh(self) -> None:
        """Show the session's draft in every widget."""
        self._updating = True
        try:
            d = self._session.draft
            self._enabled.setChecked(d.enabled)
            self._personality_buttons[d.personality].setChecked(True)
            self._adaptive.setChecked(d.adaptive_inactivity)
            self._threshold.setValue(d.inactivity_threshold_seconds)
            self._focus.setChecked(d.focus_loss_detection)
            self._grace.setValue(d.focus_loss_grace_seconds)
            self._interventions.setChecked(d.interventions_enabled)
            self._visual.setChecked(d.visual_notifications)
            self._system.setChecked(d.system_notifications)
            self._voice.setChecked(d.voice_interventions)
            self._volume.setValue(round(d.voice_volume * 100))
            self._volume_value.setText(f"{round(d.voice_volume * 100)}%")
            self._cooldown.setValue(d.intervention_cooldown_seconds)
            self._reminders.setChecked(d.persistent_reminders)
            self._interval.setValue(d.reminder_interval_seconds)
            self._escalation.setChecked(d.escalation)
            self._refresh_custom_list()
        finally:
            self._updating = False
        self._new_samples(reset=True)
        self._update_personality_note()
        self._update_enabled_states()

    def _update_personality_note(self) -> None:
        info = PERSONALITY_INFO[self._session.draft.personality]
        text = _escape(info.summary)
        if info.warning:
            text += f" <b>Warning: {_escape(info.warning)}</b>"
        self._personality_note.setText(text)

    def _update_enabled_states(self) -> None:
        d = self._session.draft
        self._grace.setEnabled(d.focus_loss_detection)
        for widget in (
            self._visual,
            self._system,
            self._voice,
            self._cooldown,
            self._reminders,
            self._escalation,
        ):
            widget.setEnabled(d.interventions_enabled)
        voice_on = d.interventions_enabled and d.voice_interventions
        voice_widgets: tuple[QWidget, ...] = (self._volume, self._volume_label, self._volume_value)
        for dependent in voice_widgets:
            dependent.setEnabled(voice_on)  # labels grey out with the control they describe
        reminders_on = d.interventions_enabled and d.persistent_reminders
        reminder_widgets: tuple[QWidget, ...] = (self._interval, self._every_label)
        for dependent in reminder_widgets:
            dependent.setEnabled(reminders_on)

    def _on_volume(self, value: int) -> None:
        self._volume_value.setText(f"{value}%")
        self._set(voice_volume=value / 100)

    # -- Custom messages -----------------------------------------------------------------------

    def _category_key(self) -> str:
        return str(self._category.currentData())

    def _refresh_custom_list(self) -> None:
        was_updating, self._updating = self._updating, True
        try:
            self._custom_list.clear()
            for text in self._session.custom(self._category_key()):
                self._custom_list.addItem(self._editable_item(text))
        finally:
            self._updating = was_updating
        self._update_category_counts()

    def _update_category_counts(self) -> None:
        for index, (key, label) in enumerate(CUSTOM_CATEGORY_LABELS.items()):
            count = len([t for t in self._session.custom(key) if t.strip()])
            self._category.setItemText(index, f"{label} ({count})" if count else label)

    def _editable_item(self, text: str) -> QListWidgetItem:
        item = QListWidgetItem(text)
        item.setFlags(
            Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEditable
        )
        return item

    def _on_custom_edited(self, item: QListWidgetItem | None) -> None:
        if self._updating or item is None:
            return
        row = self._custom_list.row(item)
        self._session.edit_custom(self._category_key(), row, item.text())
        self._update_category_counts()
        self._new_samples(reset=True)

    def _add_custom(self) -> None:
        row = self._session.add_custom(self._category_key(), NEW_MESSAGE_TEXT)
        self._refresh_custom_list()
        item = self._custom_list.item(row)
        if item is not None:
            self._custom_list.setCurrentItem(item)
            self._custom_list.editItem(item)
        self._new_samples(reset=True)

    def _edit_custom(self) -> None:
        item = self._custom_list.currentItem()
        if item is not None:
            self._custom_list.editItem(item)

    def _remove_custom(self) -> None:
        row = self._custom_list.currentRow()
        if row < 0:
            return
        self._session.remove_custom(self._category_key(), row)
        self._refresh_custom_list()
        self._new_samples(reset=True)

    # -- Previews --------------------------------------------------------------------------------

    def _preview_kind_value(self) -> DistractionKind:
        return DistractionKind(str(self._preview_kind.currentData()))

    def _new_samples(self, *, reset: bool = False) -> None:
        if reset or self._preview is None:
            self._preview = MessagePreview(
                self._session.draft.personality, self._session.custom_messages()
            )
        messages = self._preview.samples(self._preview_kind_value(), PREVIEW_COUNT)
        self._sample_texts = [m.text for m in messages]
        items = "".join(
            f"<li>{_escape(m.text)}{' <i>(yours)</i>' if m.custom else ''}</li>" for m in messages
        )
        self._samples.setText(f"<ul style='margin-left: 0px'>{items}</ul>")

    def _sample_text(self) -> str:
        preview = MessagePreview(self._session.draft.personality, self._session.custom_messages())
        return preview.samples(self._preview_kind_value(), 1)[0].text

    def _test_voice(self) -> None:
        result = self._previews.test_voice(self._sample_text(), self._session.draft.voice_volume)
        self._show_status(result.message)

    def _test_notification(self) -> None:
        result = self._previews.test_notification(self._sample_text())
        self._show_status(result.message)

    # -- Layout helpers ------------------------------------------------------------------------

    def _apply_size(self) -> None:
        screen = self._dialog.screen()
        if screen is None:
            size, minimum = PREFERRED_SIZE, MINIMUM_SIZE
        else:
            area = screen.availableGeometry()
            size, minimum = fit_size(PREFERRED_SIZE, MINIMUM_SIZE, (area.width(), area.height()))
        self._dialog.setMinimumSize(*minimum)
        self._dialog.resize(*size)

    def _page(self) -> tuple[QWidget, QVBoxLayout]:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(SPACING)
        return page, layout

    def _section(
        self, layout: QVBoxLayout, title: str, *, first: bool = False, stretch: int = 0
    ) -> QVBoxLayout:
        """A bold heading followed by the section's controls (no group-box padding)."""
        if not first:
            layout.addSpacing(SECTION_GAP - SPACING)
        heading = QLabel(title)
        heading.setFont(self._heading_font)
        heading.setAccessibleName(f"{title} section")
        layout.addWidget(heading)
        body = QVBoxLayout()
        body.setSpacing(SPACING)
        layout.addLayout(body, stretch)
        return body

    def _form(self, body: QVBoxLayout) -> QFormLayout:
        form = QFormLayout()
        form.setHorizontalSpacing(SPACING * 2)
        form.setVerticalSpacing(SPACING)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        body.addLayout(form)
        return form

    def _note(self, text: str, details: str | None = None, *, indent: bool = False) -> QLabel:
        """A short description in the secondary (slightly smaller) font."""
        label = QLabel(text)
        label.setWordWrap(True)
        label.setFont(self._note_font)
        if details:
            self._tip(label, details)
        if indent:
            label.setContentsMargins(self._indent, 0, 0, 0)
        return label

    @staticmethod
    def _tip(widget: QWidget, text: str) -> None:
        """Hover help that screen readers also get."""
        widget.setToolTip(text)
        widget.setAccessibleDescription(text)

    def _show_status(self, text: str) -> None:
        self._status.setText(text)

    def _seconds_box(self, field: str) -> QDoubleSpinBox:
        low, high = NUMBER_RANGES[field]
        box = QDoubleSpinBox()
        box.setRange(low, high)
        box.setDecimals(1)
        box.setSingleStep(1.0)
        box.setSuffix(" s")
        box.setAccessibleName(field.replace("_", " "))
        box.setMinimumWidth(box.fontMetrics().horizontalAdvance("3600.0 s") + 48)
        box.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        box.valueChanged.connect(lambda value, f=field: self._set(**{f: value}))
        return box

    def _banner(self, text: str) -> QWidget:
        banner = QWidget()
        row = QHBoxLayout(banner)
        row.setContentsMargins(0, 0, 0, 0)
        icon = QLabel()
        style = self._dialog.style()
        if style is not None:
            pixmap = style.standardIcon(QStyle.StandardPixmap.SP_MessageBoxWarning).pixmap(20, 20)
            icon.setPixmap(pixmap)
        row.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        label = QLabel(text)
        label.setWordWrap(True)
        row.addWidget(label, 1)
        return banner

    def _scroll(self, page: QWidget) -> QWidget:
        """A vertically scrolling tab with a "More below" button while content is clipped."""
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(page)
        more = QToolButton()
        more.setText(MORE_BELOW_TEXT)
        more.setAutoRaise(True)
        more.setFont(self._note_font)
        more.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
        self._tip(more, "More settings below. Click or scroll to see them.")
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
        self._more_buttons.append(more)
        return container


def _escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
