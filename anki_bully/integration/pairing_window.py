"""The phone pairing window (Settings → Detection → Pair phone…), Phase 6C.

Non-modal, a child of the settings window. It asks the companion for a fresh
single-use offer, shows it as a QR code and as a typed code with this
computer's address, counts down its two minutes, and when a phone connects
shows the 6-digit code to compare with the phone's. Closing it (or "Don't
match") refuses the pairing; nothing is paired without "Codes match".

The QR code is drawn black on white whatever the theme (a scanner needs the
contrast), from raw grayscale pixels; no colors or style sheets are set. It
uses the vendored ``qrcodegen`` (see ``vendor/__init__.py``). The offer's
secret is shown on screen only, never logged.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from aqt.qt import (
    QDialog,
    QDialogButtonBox,
    QFontDatabase,
    QImage,
    QLabel,
    QPixmap,
    QScrollArea,
    Qt,
    QTimer,
    QVBoxLayout,
    QWidget,
)

from ..vendor.qrcodegen import QrCode
from .companion import CompanionError, PairingState
from .layout import (
    SPACING,
    FitChrome,
    Reflow,
    WrapPushButton,
    apply_size,
    heading_font,
    note_font,
    page,
    release_when_destroyed,
    scroll_with_more,
    set_tip,
)

if TYPE_CHECKING:
    from .addon import CompanionHooks

WINDOW_TITLE = "Pair a Phone"
PREFERRED_SIZE = (420, 560)
MINIMUM_SIZE = (300, 300)
POLL_MS = 500
QR_TARGET_PIXELS = 240
QR_BORDER = 4  # modules of quiet zone, as the standard requires


def qr_image(text: str, target: int = QR_TARGET_PIXELS) -> QImage:
    """``text`` as a QR code: black modules on white, whole pixels per module."""
    code = QrCode.encode_text(text, QrCode.Ecc.MEDIUM)
    modules = code.get_size() + 2 * QR_BORDER
    scale = max(3, target // modules)
    side = modules * scale
    rows = bytearray()
    for y in range(side):
        my = y // scale - QR_BORDER
        for x in range(side):
            mx = x // scale - QR_BORDER
            rows.append(0 if code.get_module(mx, my) else 255)
    image = QImage(bytes(rows), side, side, side, QImage.Format.Format_Grayscale8)
    return image.copy()  # own the pixels (the bytes above are temporary)


class PairingWindow:
    def __init__(self, parent: Any, hooks: CompanionHooks) -> None:
        self._hooks = hooks
        self._open = True
        self._shown_uri: str | None = None
        self._answered = False
        dialog = QDialog(parent)
        self._dialog = dialog
        dialog.setWindowTitle(WINDOW_TITLE)
        dialog.setModal(False)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.setSizeGripEnabled(True)
        apply_size(dialog, PREFERRED_SIZE, MINIMUM_SIZE)
        FitChrome(dialog, dialog.minimumHeight())
        dialog.finished.connect(self._on_finished)
        release_when_destroyed(self, dialog)

        outer = QVBoxLayout(dialog)
        outer.setSpacing(SPACING)
        content, layout = page()
        self._intro = self._label(
            "In the Card Bully app on your iPhone, choose Pair and scan this code. Both "
            "devices must be on the same Wi-Fi.",
        )
        layout.addWidget(self._intro)

        self._qr = QLabel()
        self._qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._qr.setAccessibleName("Pairing QR code")
        set_tip(self._qr, "Scan with the Card Bully iPhone app, or type the code below instead.")
        layout.addWidget(self._qr)

        self._manual = self._label("")
        self._manual.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self._manual.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self._manual.setAccessibleName("Pairing code to type")
        layout.addWidget(self._manual)
        self._countdown = self._label("", note=True)
        self._countdown.setAccessibleName("Time left")
        layout.addWidget(self._countdown)

        # Shown once a phone connects with the offer.
        self._confirm = QWidget()
        confirm_layout = QVBoxLayout(self._confirm)
        confirm_layout.setContentsMargins(0, 0, 0, 0)
        confirm_layout.addWidget(self._label("Does your phone show this code?"))
        self._code = QLabel()
        self._code.setFont(heading_font(dialog))
        self._code.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._code.setAccessibleName("Confirmation code")
        confirm_layout.addWidget(self._code)
        self._match = WrapPushButton("Codes &match")
        self._match.clicked.connect(self._on_match)
        self._mismatch = WrapPushButton("&Don't match")
        self._mismatch.clicked.connect(self._on_mismatch)
        confirm_layout.addWidget(Reflow([self._match, self._mismatch]))
        self._confirm.setVisible(False)
        layout.addWidget(self._confirm)

        self._result = self._label("")
        self._result.setAccessibleName("Pairing status")
        layout.addWidget(self._result)
        layout.addStretch(1)
        # Scrolls (with a "More below" button) when large text makes it taller than the screen.
        container, self._more, self._area = scroll_with_more(
            content, note_font(dialog), "More below. Click or scroll to see it."
        )
        outer.addWidget(container, 1)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(dialog.reject)
        outer.addWidget(buttons)
        self._buttons = buttons

        self._timer = QTimer(dialog)
        self._timer.setInterval(POLL_MS)
        self._timer.timeout.connect(self._refresh)
        self._start()

    # -- Lifecycle --------------------------------------------------------------------------

    @property
    def is_open(self) -> bool:
        return self._open

    @property
    def dialog(self) -> QDialog:
        return self._dialog

    @property
    def scroll_area(self) -> QScrollArea:
        return self._area

    def show(self) -> None:
        self._dialog.show()

    def bring_to_front(self) -> None:
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()

    def close(self) -> None:
        if self._open:
            self._dialog.reject()

    def _on_finished(self, _result: int) -> None:
        if not self._open:
            return
        self._open = False
        self._timer.stop()
        status = self._hooks.status()
        if status is not None and status.pairing in (PairingState.WAITING, PairingState.CONFIRM):
            self._hooks.cancel_pairing()  # closing means no

    # -- Behaviour ------------------------------------------------------------------------------

    def _start(self) -> None:
        try:
            self._hooks.begin_pairing()
        except CompanionError as exc:
            self._result.setText(str(exc))
            self._qr.setVisible(False)
            return
        self._timer.start()
        self._refresh()

    def _refresh(self) -> None:
        status = self._hooks.status()
        if status is None:
            self._show_result("The phone companion was turned off.")
            return
        pairing = status.pairing
        waiting = pairing is PairingState.WAITING and status.offer is not None
        self._qr.setVisible(waiting)
        self._manual.setVisible(waiting)
        self._countdown.setVisible(waiting)
        self._confirm.setVisible(pairing is PairingState.CONFIRM and not self._answered)
        if waiting and status.offer is not None:
            uri = status.offer.to_uri()
            if uri != self._shown_uri:
                self._shown_uri = uri
                self._qr.setPixmap(QPixmap.fromImage(qr_image(uri)))
                # Groups separated by spaces, not hyphens: text never breaks between a
                # hyphen and a digit, so "WXYZ-2ABC-3DEF…" could run past the window's
                # edge at large text. Both parsers accept either.
                code = status.offer.manual_code().replace("-", " ")
                self._manual.setText(f"Or type: {code}\nAddress: {status.address or '?'}")
            self._countdown.setText(f"Expires in {int(status.offer_remaining)} s.")
            self._result.setText("")
        elif pairing is PairingState.CONFIRM:
            self._code.setText(status.code or "")
            self._result.setText("Finishing…" if self._answered else "")
        elif pairing is PairingState.PAIRED:
            self._show_result("Paired. You can close this window.")
        elif pairing is PairingState.FAILED:
            self._show_result("Not paired. Close this window and try again.")
        elif pairing is PairingState.EXPIRED:
            self._show_result("The code expired. Close this window and try again.")
        elif pairing is PairingState.NONE:
            self._show_result("Pairing was cancelled.")

    def _show_result(self, text: str) -> None:
        self._timer.stop()
        for widget in (self._qr, self._manual, self._countdown, self._confirm):
            widget.setVisible(False)
        self._result.setText(text)

    def _on_match(self, _checked: bool = False) -> None:
        self._answer(True)

    def _on_mismatch(self, _checked: bool = False) -> None:
        self._answer(False)

    def _answer(self, codes_match: bool) -> None:
        self._answered = True
        self._hooks.answer_confirmation(codes_match)
        self._refresh()

    def _label(self, text: str, *, note: bool = False) -> QLabel:
        label = QLabel(text)
        label.setWordWrap(True)
        label.setTextFormat(Qt.TextFormat.PlainText)
        if note:
            label.setFont(note_font(self._dialog))
        return label
