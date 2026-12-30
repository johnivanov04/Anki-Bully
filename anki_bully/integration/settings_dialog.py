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
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFont,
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
    QTimer,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.config import NUMBER_RANGES
from ..core.distraction import DistractionKind
from ..core.messages import (
    MAX_CUSTOM_MESSAGE_LENGTH,
    MAX_CUSTOM_MESSAGES_PER_KEY,
    ComposedMessage,
    Personality,
)
from ..core.settings import (
    CUSTOM_CATEGORY_LABELS,
    PERSONALITY_INFO,
    PRIVACY_POINTS,
    MessagePreview,
    SettingsSession,
    voice_details,
    voice_note,
)
from ..core.voice import VOICE_TYPE_LABELS, VoiceType
from .companion import CAPABILITIES, describe_status
from .layout import (
    MORE_BELOW_TEXT,
    NOTE_SCALE,
    PAGE_MARGINS,
    SCREEN_FRACTION,
    SECTION_GAP,
    SPACING,
    FitChrome,
    Reflow,
    WrapCheckBox,
    WrapComboBox,
    WrapPushButton,
    WrapRadioButton,
    apply_size,
    escape,
    fit_minimum_width,
    fit_size,
    release_when_destroyed,
    scroll_with_more,
)
from .layout import heading_font as _heading_font
from .layout import note_font as _note_font
from .layout import page as _layout_page
from .layout import section as _layout_section
from .layout import set_tip as _set_tip

__all__ = [
    "MORE_BELOW_TEXT",
    "NOTE_SCALE",
    "PAGE_MARGINS",
    "SCREEN_FRACTION",
    "SECTION_GAP",
    "SPACING",
    "SettingsWindow",
    "fit_size",
]

if TYPE_CHECKING:
    from .addon import SettingsHooks
    from .pairing_window import PairingWindow

WINDOW_TITLE = "Anki Bully Settings"
PREVIEW_COUNT = 3
VOICE_SAMPLE_POOL = 50
"""Natural-voice previews look through up to this many messages for a recorded one."""
PREVIEW_KINDS = (
    (DistractionKind.INACTIVITY, "Inactivity"),
    (DistractionKind.FOCUS_LOSS, "Switching away"),
)
NEW_MESSAGE_TEXT = "New message"

PREFERRED_SIZE = (600, 580)
MINIMUM_SIZE = (420, 340)
SWITCH_GAP = 8
"""Between the master switch (and any banners) and the tabs."""

ADAPTIVE_NOTE = (
    "Automatically learns how long you usually spend on questions and answers. Until "
    "enough review history is available, Anki Bully uses your fixed threshold."
)
ADAPTIVE_DETAILS = (
    "Separately for questions and answers: median plus 3 times the scaled MAD of your last 100 "
    "clean timings, kept between 25 and 180 seconds. 20 timings are needed per side. "
    "Timings start over when Anki restarts or you switch profiles, unless "
    '"Remember learned timings" is on (Data tab).'
)


class SettingsWindow:
    def __init__(self, parent: Any, hooks: SettingsHooks) -> None:
        self._hooks = hooks
        self._session = SettingsSession(hooks.load_config())
        self._saved_companion = _companion_on(self._session)
        self._open = True
        self._updating = False
        self._preview: MessagePreview | None = None
        self._sample_texts: list[str] = []
        self._more_buttons: list[QToolButton] = []
        self._pairing: PairingWindow | None = None
        self._scroll_areas: list[QScrollArea] = []

        dialog = QDialog(parent)
        self._dialog = dialog
        dialog.setWindowTitle(WINDOW_TITLE)
        dialog.setModal(False)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setSizeGripEnabled(True)
        self._apply_size()
        FitChrome(dialog, dialog.minimumHeight())  # owned by the dialog
        dialog.finished.connect(self._on_finished)
        release_when_destroyed(self, dialog)
        self._previews = hooks.make_previews(dialog)

        self._heading_font: QFont = _heading_font(dialog)
        self._note_font: QFont = _note_font(dialog)
        style = dialog.style()
        self._indent = (
            style.pixelMetric(QStyle.PixelMetric.PM_IndicatorWidth)
            + style.pixelMetric(QStyle.PixelMetric.PM_CheckBoxLabelSpacing)
            if style is not None
            else 20
        )

        layout = QVBoxLayout(dialog)
        layout.setSpacing(SPACING)
        self._enabled = WrapCheckBox("&Enable Anki Bully")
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

        reload_button = WrapPushButton("&Reload")
        reload_button.clicked.connect(lambda _checked=False: self._reload())
        self._external_banner = Reflow(
            [
                self._banner("These settings were changed elsewhere after this window opened."),
                reload_button,
            ],
            stretch=(1, 0),
            fit="minimum",
        )
        self._external_banner.setVisible(False)
        layout.addWidget(self._external_banner)

        layout.addSpacing(SWITCH_GAP)
        # Not document mode: on macOS that draws flat tabs whose selection is hard to
        # see. The default mode uses the style's own segmented, theme-aware tabs.
        self._tabs = QTabWidget()
        # Scroll arrows rather than a window too wide for the tab bar (large text).
        self._tabs.setUsesScrollButtons(True)
        self._tabs.addTab(self._scroll(self._personality_tab()), "&Personality")
        self._tabs.addTab(self._scroll(self._detection_tab()), "&Detection")
        self._tabs.addTab(self._scroll(self._alerts_tab()), "&Alerts")
        self._tabs.addTab(self._scroll(self._data_tab()), "Yo&ur data")
        self._tabs.addTab(self._scroll(self._privacy_tab()), "Pri&vacy")
        layout.addWidget(self._tabs, 1)

        self._status = QLabel()
        self._status.setWordWrap(True)
        self._status.setTextFormat(Qt.TextFormat.PlainText)  # may show a chosen file's name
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
        # Only the button box itself is kept: PyQt can't tell when Qt deletes the
        # buttons it created, and a kept reference to one could later be handed back
        # for a different object at the same address (a crash on Linux CI).
        self._buttons = buttons
        # Enter means Save: no other push button may become the default when focused.
        # The page buttons are WrapPushButtons, which never are; the box's own are
        # set here. Never findChildren(QPushButton): PyQt filters a dialog's
        # children by their Python wrappers, and a stale one (an object Qt deleted,
        # its address reused) passes for a button (Windows CI crashed on that).
        for push in buttons.buttons():
            if isinstance(push, QPushButton):
                push.setAutoDefault(push is save)
        del save, cancel, defaults

        self._refresh()
        # The phone status changes on its own (connections, monitoring): poll it while open.
        self._companion_timer = QTimer(dialog)
        self._companion_timer.setInterval(1000)
        self._companion_timer.timeout.connect(self._refresh_companion)
        self._companion_timer.start()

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
        # Fonts and styles differ by platform (Windows needs more width than macOS):
        # never let the window get narrower than its widest tab needs.
        fit_minimum_width(self._dialog, self._scroll_areas, MINIMUM_SIZE[0])
        save = self._buttons.button(QDialogButtonBox.StandardButton.Save)
        if save is not None:
            save.setDefault(True)

    def bring_to_front(self) -> None:
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()

    def close(self) -> None:
        if self._open:
            self._dialog.reject()

    def config_changed_externally(self) -> None:
        stored = self._hooks.load_config()
        self._saved_companion = _companion_on(SettingsSession(stored))
        if self._session.changed_externally(stored):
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
        self._saved_companion = _companion_on(self._session)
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
        self._companion_timer.stop()
        pairing, self._pairing = self._pairing, None
        if pairing is not None:
            pairing.close()
        self._previews.stop()
        self._hooks.on_closed()

    # -- Tabs ----------------------------------------------------------------------------------

    def _personality_tab(self) -> QWidget:
        page, layout = self._page()

        body = self._section(layout, "Personality", first=True)
        self._personality_group = QButtonGroup(page)
        self._personality_buttons: dict[Personality, QRadioButton] = {}
        for personality, info in PERSONALITY_INFO.items():
            title = f"&{info.title}" + (f" {info.tag}" if info.tag else "")
            button = WrapRadioButton(title)
            details = info.summary + (f" Warning: {info.warning}" if info.warning else "")
            self._tip(button, details)
            self._personality_group.addButton(button)
            self._personality_buttons[personality] = button
            button.toggled.connect(lambda on, p=personality: self._on_personality(on, p))
        # Two per row, or one per row when that doesn't fit.
        body.addWidget(
            Reflow(
                list(self._personality_buttons.values()),
                columns=2,
                stretch=(1, 1),
                spacing=SPACING * 3,
            )
        )
        self._personality_note = self._note("")
        self._personality_note.setTextFormat(Qt.TextFormat.RichText)
        body.addWidget(self._personality_note)

        body = self._section(layout, "Examples")
        kind_label = QLabel("Sho&w examples for:")
        kind_label.setWordWrap(True)
        self._preview_kind = WrapComboBox()
        for kind, label in PREVIEW_KINDS:
            self._preview_kind.addItem(label, kind.value)
        kind_label.setBuddy(self._preview_kind)
        self._preview_kind.currentIndexChanged.connect(lambda _i: self._new_samples())
        more = WrapPushButton("Show &more")
        self._tip(more, "Show other messages from the same personality.")
        more.clicked.connect(lambda _checked=False: self._new_samples())
        body.addWidget(Reflow([kind_label, self._preview_kind, more], stretch=(0, 1, 0)))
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
        category_label = QLabel("Ca&tegory:")
        category_label.setWordWrap(True)
        self._category = WrapComboBox()
        for key, label in CUSTOM_CATEGORY_LABELS.items():
            self._category.addItem(label, key)
        category_label.setBuddy(self._category)
        self._category.currentIndexChanged.connect(lambda _i: self._refresh_custom_list())
        body.addWidget(Reflow([category_label, self._category], stretch=(0, 1)))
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
        add = WrapPushButton("A&dd")
        add.clicked.connect(lambda _checked=False: self._add_custom())
        edit = WrapPushButton("&Edit")
        edit.clicked.connect(lambda _checked=False: self._edit_custom())
        remove = WrapPushButton("Re&move")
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
        self._adaptive = WrapCheckBox("&Learn my pace automatically")
        self._tip(self._adaptive, ADAPTIVE_DETAILS)
        self._adaptive.toggled.connect(lambda on: self._set(adaptive_inactivity=on))
        body.addWidget(self._adaptive)
        body.addWidget(self._note(ADAPTIVE_NOTE, ADAPTIVE_DETAILS, indent=True))
        self._threshold = self._seconds_box("inactivity_threshold_seconds")
        self._field(body, "&Fixed threshold:", self._threshold)
        self._tip(
            self._threshold,
            "Time without a new question, answer reveal or grade before it counts as "
            "inactivity. Used when learning is off and until enough history exists.",
        )

        body = self._section(layout, "Switching away")
        self._focus = WrapCheckBox("Detect when I &switch to another app")
        focus_details = (
            "Only checks whether Anki is the active application, never which app you "
            "switched to. Anki's own windows (Browse, Edit, ...) never count."
        )
        self._tip(self._focus, focus_details)
        self._focus.toggled.connect(lambda on: self._set(focus_loss_detection=on))
        body.addWidget(self._focus)
        body.addWidget(self._note("Anki's own windows never count.", focus_details, indent=True))
        self._grace = self._seconds_box("focus_loss_grace_seconds")
        self._field(body, "&Grace period:", self._grace)
        self._tip(self._grace, "How long you can be away before it counts.")

        body = self._section(layout, "Phone companion")
        self._companion = WrapCheckBox("Use a paired &phone (local network)")
        companion_details = (
            "Off by default. A phone with the Card Bully iPhone app reports distracting app use "
            "over your local Wi-Fi, only while you review. No cloud, no account; no app "
            "names or content are sent. Anki listens for the phone only while you review "
            "or pair. " + CAPABILITIES
        )
        self._tip(self._companion, companion_details)
        self._companion.toggled.connect(lambda on: self._set(mobile_companion=on))
        body.addWidget(self._companion)
        body.addWidget(
            self._note(
                "Off by default. One phone per profile, same Wi-Fi only.",
                companion_details,
                indent=True,
            )
        )
        self._companion_status = self._note("")
        self._companion_status.setTextFormat(Qt.TextFormat.PlainText)
        self._companion_status.setAccessibleName("Phone status")
        body.addWidget(self._companion_status)
        body.addWidget(self._note(CAPABILITIES))
        self._pair = WrapPushButton("Pair p&hone…")
        self._tip(
            self._pair,
            "Shows a QR code and a typed code for the Card Bully iPhone app (2 minutes).",
        )
        self._pair.clicked.connect(self._open_pairing)
        self._unpair = WrapPushButton("U&npair")
        self._tip(self._unpair, "Forgets the phone and deletes its key from this computer.")
        self._unpair.clicked.connect(self._on_unpair)
        body.addWidget(Reflow([self._pair, self._unpair]))
        layout.addStretch(1)
        return page

    def _alerts_tab(self) -> QWidget:
        page, layout = self._page()
        self._interventions = WrapCheckBox("&Intervene when I get distracted")
        self._tip(self._interventions, "When off, distractions are only written to the log.")
        self._interventions.toggled.connect(lambda on: self._set(interventions_enabled=on))
        layout.addWidget(self._interventions)

        body = self._section(layout, "Delivery")
        self._visual = WrapCheckBox("Show a notice in &Anki")
        self._tip(
            self._visual,
            "A small notice over the review that never takes keyboard focus. If Anki is "
            "in the background, it waits until you come back.",
        )
        self._visual.toggled.connect(lambda on: self._set(visual_notifications=on))
        body.addWidget(self._visual)
        self._system = WrapCheckBox("&OS notifications when Anki is in the background")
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
        self._voice = WrapCheckBox("Read messages al&oud")
        self._tip(
            self._voice,
            "Played on this computer with the voice chosen below; nothing is sent anywhere. "
            "Never talks over card audio or itself, and stops when card audio starts. "
            "Verified on macOS only.",
        )
        self._voice.toggled.connect(lambda on: self._set(voice_interventions=on))
        body.addWidget(self._voice)
        volume_label = QLabel("&Volume:")
        volume_label.setWordWrap(True)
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
        # Side by side while it fits, else stacked (large text, narrow window).
        volume_row = Reflow(
            [volume_label, self._volume, self._volume_value],
            stretch=(0, 1, 0),
            fit="minimum",  # like the box layout it replaces
            vertical="fill",
        )
        volume_row.setContentsMargins(self._indent, 0, 0, 0)
        body.addWidget(volume_row)
        voice_label = QLabel("Voice &type:")
        voice_label.setWordWrap(True)
        self._voice_type_label = voice_label
        self._voice_type = WrapComboBox()
        for voice_type, label in VOICE_TYPE_LABELS.items():
            self._voice_type.addItem(label, voice_type.value)
        self._voice_type.setAccessibleName("Voice")
        voice_label.setBuddy(self._voice_type)
        self._voice_type.currentIndexChanged.connect(self._on_voice_type)
        voice_row = Reflow([voice_label, self._voice_type])
        voice_row.setContentsMargins(self._indent, 0, 0, 0)
        body.addWidget(voice_row)
        self._natural_status = self._previews.natural_voice_status()
        self._voice_note = self._note("", indent=True)
        self._voice_note.setTextFormat(Qt.TextFormat.PlainText)
        self._tip(self._voice_type, voice_details(self._natural_status))
        self._tip(self._voice_note, voice_details(self._natural_status))
        body.addWidget(self._voice_note)
        test_voice = WrapPushButton("Test &voice")
        test_notice = WrapPushButton("Test &notification")
        tests_details = (
            "Uses your current, unsaved personality, voice and volume. Tests don't count as "
            "distractions and don't affect the cooldown."
        )
        for push in (test_voice, test_notice):
            self._tip(push, tests_details)
        test_voice.clicked.connect(lambda _checked=False: self._test_voice())
        test_notice.clicked.connect(lambda _checked=False: self._test_notification())
        body.addWidget(Reflow([test_voice, test_notice]))

        body = self._section(layout, "Timing")
        self._cooldown = self._seconds_box("intervention_cooldown_seconds")
        self._field(body, "&Cooldown:", self._cooldown, own_form=False)
        self._tip(
            self._cooldown,
            "Minimum time between messages. A distraction that starts during the cooldown "
            "gets its message when it ends, if you're still distracted.",
        )
        self._reminders = WrapCheckBox("&Repeat while I stay distracted")
        self._tip(
            self._reminders,
            "Sends a short reminder at this interval until you come back or review again.",
        )
        self._reminders.toggled.connect(lambda on: self._set(persistent_reminders=on))
        self._interval = self._seconds_box("reminder_interval_seconds")
        self._interval.setAccessibleName("Reminder interval")
        every = QLabel("ever&y")
        self._every_label = every
        every.setBuddy(self._interval)
        interval = Reflow([every, self._interval], fit="minimum", vertical="fill")
        body.addWidget(Reflow([self._reminders, interval]))
        self._escalation = WrapCheckBox("&Escalate after repeated distractions")
        self._tip(
            self._escalation,
            "From the second distraction in a session, messages say how many there have "
            "been. Never changes the personality.",
        )
        self._escalation.toggled.connect(lambda on: self._set(escalation=on))
        body.addWidget(self._escalation)
        layout.addStretch(1)
        return page

    def _data_tab(self) -> QWidget:
        page, layout = self._page()
        body = self._section(layout, "Focus Report", first=True)
        self._analytics = WrapCheckBox("Save &focus analytics on this computer")
        analytics_details = (
            "Off by default. Saves per-session totals for this profile: time, estimated "
            "focus, detected distractions, review counts and how soon you resumed after a "
            "message. Never card content, deck names, card IDs or message text. Turning "
            "it off stops recording at once; saved data stays until you delete it."
        )
        self._tip(self._analytics, analytics_details)
        self._analytics.toggled.connect(lambda on: self._set(analytics_enabled=on))
        body.addWidget(self._analytics)
        body.addWidget(
            self._note(
                "Off by default. Session totals only, for this profile.",
                analytics_details,
                indent=True,
            )
        )
        self._open_report = WrapPushButton("&Open Focus Report")
        self._open_report.clicked.connect(lambda _checked=False: self._run_data("report"))
        self._export = WrapPushButton("E&xport CSV…")
        self._tip(self._export, "Save every recorded session of this profile as a CSV file.")
        self._export.clicked.connect(lambda _checked=False: self._run_data("export"))
        self._delete = WrapPushButton("De&lete focus data…")
        self._tip(
            self._delete,
            "Deletes this profile's saved analytics from this computer, after asking.",
        )
        self._delete.clicked.connect(lambda _checked=False: self._run_data("delete"))
        # Two per row, or one per row when that doesn't fit.
        body.addWidget(Reflow([self._open_report, self._export, self._delete], columns=2))

        body = self._section(layout, "Learned timings")
        self._persist = WrapCheckBox("Remember learned &timings between sessions")
        persist_details = (
            "Off by default. Keeps the question and answer timings used for adaptive "
            "detection (bare durations, nothing else) when Anki restarts. Off: they stay in "
            "memory and start over. Turning it off deletes the saved copy."
        )
        self._tip(self._persist, persist_details)
        self._persist.toggled.connect(lambda on: self._set(persist_adaptive_history=on))
        body.addWidget(self._persist)
        body.addWidget(
            self._note("Off by default. Independent of analytics.", persist_details, indent=True)
        )
        self._learning = self._note("")
        self._learning.setAccessibleName("Learning progress")
        body.addWidget(self._learning)
        reset_row = QHBoxLayout()
        self._reset_timings = WrapPushButton("Re&set learned timings…")
        self._tip(
            self._reset_timings,
            "Forgets what was learned (in memory and on disk). Applies immediately.",
        )
        self._reset_timings.clicked.connect(lambda _checked=False: self._run_data("reset"))
        reset_row.addWidget(self._reset_timings)
        reset_row.addStretch(1)
        body.addLayout(reset_row)

        body = self._section(layout, "Where it's stored")
        self._location = self._note("")
        self._location.setTextFormat(Qt.TextFormat.PlainText)
        self._location.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._location.setAccessibleName("Storage location")
        body.addWidget(self._location)
        body.addWidget(
            self._note(
                "In this add-on's folder, never in your collection, and never synced. "
                "Removing the add-on moves it to the Trash with the add-on.",
                "Anki keeps the add-on's user_files folder when the add-on updates and "
                "doesn't sync it. Your computer's own backups (Time Machine, etc.) may "
                "include it.",
            )
        )
        layout.addStretch(1)
        self._refresh_data_status()
        return page

    def _run_data(self, action: str) -> None:
        from . import data_actions

        data = self._hooks.data
        if data is None:
            return
        if action == "report":
            data.open_report()
            return
        if action == "export":
            message = data_actions.export_csv(self._dialog, data)
        elif action == "delete":
            message = data_actions.delete_analytics(self._dialog, data)
        else:
            message = data_actions.reset_timings(self._dialog, data)
        self._show_status(message)  # also clears an earlier result when cancelled
        self._refresh_data_status()

    def _refresh_data_status(self) -> None:
        data = self._hooks.data
        available = data is not None
        for push in (self._open_report, self._export, self._delete, self._reset_timings):
            push.setEnabled(available)
        if data is None:
            self._learning.setText("")
            self._location.setText("Not available.")
            return
        learning = data.learning()
        parts = []
        for phase in learning.phases:
            name = "Questions" if phase.phase.value == "question" else "Answers"
            if phase.learned:
                parts.append(f"{name}: learned ({phase.samples} timings)")
            else:
                parts.append(f"{name}: {phase.samples} of {phase.needed} timings")
        self._learning.setText("; ".join(parts) + ".")
        status = data.status()
        if status is None:
            self._location.setText("Open a profile to see where its data is stored.")
            self._export.setEnabled(False)
            self._delete.setEnabled(False)
        elif status.location is None:
            self._location.setText("Nothing is stored for this profile.")
            self._export.setEnabled(False)
            self._delete.setEnabled(False)
        else:
            self._location.setText(str(status.location))
            self._export.setEnabled(status.analytics_stored)
            self._delete.setEnabled(status.analytics_stored)

    def _privacy_tab(self) -> QWidget:
        page, layout = self._page()
        layout.addWidget(self._note("In short: Anki Bully runs entirely on your computer."))
        cells: list[QWidget] = []
        for title, text in PRIVACY_POINTS:
            heading = QLabel(title)
            heading.setFont(self._heading_font)
            heading.setWordWrap(True)
            body = QLabel(text)
            body.setWordWrap(True)
            body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            heading.setBuddy(body)
            cells += [heading, body]
        # Two columns while both fit (wrapping), else each point above its explanation.
        layout.addWidget(
            Reflow(
                cells,
                columns=2,
                stretch=(2, 5),
                spacing=SPACING * 2,
                vertical_spacing=SPACING + 2,
                fit="minimum",
                vertical="top",
            )
        )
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
            self._voice_type.setCurrentIndex(self._voice_type.findData(d.voice_type.value))
            self._cooldown.setValue(d.intervention_cooldown_seconds)
            self._reminders.setChecked(d.persistent_reminders)
            self._interval.setValue(d.reminder_interval_seconds)
            self._escalation.setChecked(d.escalation)
            self._analytics.setChecked(d.analytics_enabled)
            self._persist.setChecked(d.persist_adaptive_history)
            self._companion.setChecked(d.mobile_companion)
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
        voice_widgets: tuple[QWidget, ...] = (
            self._volume,
            self._volume_label,
            self._volume_value,
            self._voice_type,
            self._voice_type_label,
            self._voice_note,
        )
        for dependent in voice_widgets:
            dependent.setEnabled(voice_on)  # labels grey out with the control they describe
        self._voice_note.setText(voice_note(d.voice_type, self._natural_status))
        self._refresh_companion()
        reminders_on = d.interventions_enabled and d.persistent_reminders
        reminder_widgets: tuple[QWidget, ...] = (self._interval, self._every_label)
        for dependent in reminder_widgets:
            dependent.setEnabled(reminders_on)

    def _refresh_companion(self) -> None:
        hooks = self._hooks.companion
        status = hooks.status() if hooks is not None else None
        saved_on = self._saved_companion  # the stored setting (the timer never reads the disk)
        self._companion_status.setText(describe_status(status, turned_on=saved_on))
        running = status is not None and status.problem is None
        self._pair.setEnabled(running)
        self._unpair.setEnabled(status is not None and status.paired)
        if status is None and self._session.draft.mobile_companion and not saved_on:
            self._companion_status.setText("Save to turn it on, then pair your phone.")

    def _open_pairing(self, _checked: bool = False) -> None:
        hooks = self._hooks.companion
        if hooks is None:
            return
        self._show_status("")  # an earlier result ("Phone unpaired.") no longer applies
        if self._pairing is not None and self._pairing.is_open:
            self._pairing.bring_to_front()
            return
        from .pairing_window import PairingWindow

        self._pairing = PairingWindow(self._dialog, hooks)
        self._pairing.show()

    def _on_unpair(self, _checked: bool = False) -> None:
        hooks = self._hooks.companion
        if hooks is None:
            return
        answer = QMessageBox.question(
            self._dialog,
            "Unpair phone",
            "Forget the paired phone? It stops reporting at once, and you'll need to "
            "pair it again to use it.",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        hooks.unpair()
        self._show_status("Phone unpaired.")
        self._refresh_companion()

    def _on_voice_type(self, index: int) -> None:
        if index >= 0:
            self._set(voice_type=str(self._voice_type.itemData(index)))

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
        draft = self._session.draft
        samples: list[ComposedMessage] = []
        if draft.voice_type is VoiceType.NATURAL:
            # Every message of this kind, so a recorded one can be found if there is one.
            preview = MessagePreview(draft.personality, self._session.custom_messages())
            samples = preview.samples(self._preview_kind_value(), VOICE_SAMPLE_POOL)
        result = self._previews.test_voice(
            self._sample_text(), draft.voice_volume, voice_type=draft.voice_type, samples=samples
        )
        self._show_status(result.message)

    def _test_notification(self) -> None:
        result = self._previews.test_notification(self._sample_text())
        self._show_status(result.message)

    # -- Layout helpers ------------------------------------------------------------------------

    def _apply_size(self) -> None:
        apply_size(self._dialog, PREFERRED_SIZE, MINIMUM_SIZE)

    def _page(self) -> tuple[QWidget, QVBoxLayout]:
        return _layout_page()

    def _section(
        self, layout: QVBoxLayout, title: str, *, first: bool = False, stretch: int = 0
    ) -> QVBoxLayout:
        """A bold heading followed by the section's controls (no group-box padding)."""
        return _layout_section(layout, title, self._heading_font, first=first, stretch=stretch)

    def _field(
        self, body: QVBoxLayout, text: str, field: QWidget, *, own_form: bool = True
    ) -> QLabel:
        """A labelled field: side by side while both fit, else the field below its label.

        Not a QFormLayout: it gives a label its one-line width even where that's
        wider than the page (Windows CI, large text), so the label was cut off.
        """
        label = QLabel(text)
        label.setWordWrap(True)  # never wider than its longest word
        label.setBuddy(field)  # the shortcut and the screen-reader name
        row = Reflow([label, field], spacing=SPACING * 2)
        # Placed as the platform places a form of its own (centred on macOS, left
        # elsewhere); a row among full-width rows stays left, as it was in the form.
        style = self._dialog.style()
        hint = (
            style.styleHint(QStyle.StyleHint.SH_FormLayoutFormAlignment)
            if style is not None and own_form
            else 0
        )
        horizontal = Qt.AlignmentFlag(hint) & Qt.AlignmentFlag.AlignHorizontal_Mask
        body.addWidget(row, 0, horizontal or Qt.AlignmentFlag.AlignLeft)
        return label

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
        _set_tip(widget, text)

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
        label.setTextFormat(Qt.TextFormat.PlainText)  # may quote hand-edited config values
        row.addWidget(label, 1)
        return banner

    def _scroll(self, page: QWidget) -> QWidget:
        """A vertically scrolling tab with a "More below" button while content is clipped."""
        container, more, area = scroll_with_more(
            page, self._note_font, "More settings below. Click or scroll to see them."
        )
        self._more_buttons.append(more)
        self._scroll_areas.append(area)
        return container


_escape = escape


def _companion_on(session: SettingsSession) -> bool:
    """Whether the stored settings turn the phone companion on (a fresh session's draft
    is exactly what's stored)."""
    return session.draft.mobile_companion
