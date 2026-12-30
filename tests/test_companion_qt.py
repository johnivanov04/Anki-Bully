"""The settings window's Phone companion section and the pairing window, offscreen.

Needs Anki's ``aqt`` and PyQt6; skipped otherwise. The companion runs with the
fake link (``tests/companion_fakes``), so pairing is driven without sockets.
"""

from __future__ import annotations

import base64
import logging
import os
import secrets
import threading
import time
from collections.abc import Iterator
from typing import Any

import pytest

from anki_bully.core.companion_pairing import PairingOffer
from anki_bully.core.config import AddonConfig, config_to_raw
from anki_bully.integration.companion import CompanionService, PairingState, describe_status
from anki_bully.vendor.qrcodegen import QrCode
from tests.companion_fakes import LAN_ADDRESS, FakeLink
from tests.fakes import FakeClock
from tests.test_settings_dialog_qt import Store

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
qt = pytest.importorskip("aqt.qt", reason="needs Anki's aqt and PyQt6")

from anki_bully.integration.addon import CompanionHooks, SettingsHooks  # noqa: E402
from anki_bully.integration.pairing_window import QR_BORDER, PairingWindow, qr_image  # noqa: E402
from anki_bully.integration.settings_dialog import SettingsWindow  # noqa: E402
from tests import qt_layout  # noqa: E402


@pytest.fixture(scope="module")
def app() -> Any:
    return qt.QApplication.instance() or qt.QApplication([])


class Companion:
    def __init__(self, tmp_path: Any) -> None:
        self.clock = FakeClock()
        self.posted: list[Any] = []
        self.service = CompanionService(
            folder=lambda _create: tmp_path,
            port=47800,
            clock=self.clock,
            logger=logging.getLogger("test.qt.companion"),
            post_to_main=self.posted.append,
            events=lambda: None,
            link_factory=FakeLink,
            address_finder=lambda: LAN_ADDRESS,
        )
        self.service.start()

    @property
    def link(self) -> FakeLink:
        return FakeLink.instances[-1]

    def hooks(self) -> CompanionHooks:
        s = self.service

        def begin() -> None:
            s.begin_pairing()

        return CompanionHooks(
            status=s.status,
            begin_pairing=begin,
            cancel_pairing=s.cancel_pairing,
            answer_confirmation=s.answer_confirmation,
            unpair=s.unpair,
        )


@pytest.fixture
def companion(tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> Iterator[Companion]:
    monkeypatch.setattr(FakeLink, "instances", [])
    c = Companion(tmp_path)
    yield c
    c.service.stop()


def _settings(store: Store, companion: Companion | None) -> SettingsWindow:
    hooks = SettingsHooks(
        load_config=store.load,
        save_config=store.save,
        make_previews=store.make_previews,
        on_closed=store.on_closed,
        logger=logging.getLogger("test.qt"),
        companion=companion.hooks() if companion is not None else None,
    )
    window = SettingsWindow(None, hooks)
    window.show()
    return window


def _until(app: Any, condition: Any, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app.processEvents()
        if condition():
            return True
        time.sleep(0.005)
    return bool(condition())


# -- Status text -------------------------------------------------------------------------------


def test_status_text_keeps_paired_connected_and_monitoring_apart(companion: Companion) -> None:
    assert describe_status(None, turned_on=False) == "Off."
    assert "save" in describe_status(None, turned_on=True)
    assert describe_status(companion.service.status(), turned_on=True) == "No phone paired yet."


# -- The settings section ---------------------------------------------------------------------


def test_the_section_is_off_by_default_and_saved_with_the_rest(app: Any) -> None:
    store = Store(config_to_raw(AddonConfig()))
    window = _settings(store, None)
    try:
        assert not window._companion.isChecked()
        assert window._companion_status.text() == "Off."
        assert not window._pair.isEnabled()
        assert not window._unpair.isEnabled()
        window._companion.setChecked(True)
        assert "Save" in window._companion_status.text()
        assert window.save()
        assert store.saved[-1]["mobile_companion"] is True
        assert store.saved[-1]["mobile_companion_port"] == 47800
    finally:
        window.close()


def test_pairing_from_the_settings_window(
    app: Any, companion: Companion, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = Store({**config_to_raw(AddonConfig()), "mobile_companion": True})
    window = _settings(store, companion)
    try:
        assert window._companion.isChecked()
        assert window._pair.isEnabled()
        assert not window._unpair.isEnabled()
        window._pair.click()
        pairing = window._pairing
        assert pairing is not None
        assert pairing.is_open
        assert companion.link.listening
        assert pairing._qr.pixmap() is not None
        assert not pairing._qr.pixmap().isNull()
        assert LAN_ADDRESS in pairing._manual.text()
        offer = companion.service.status().offer
        assert offer is not None
        assert offer.manual_code().replace("-", " ") in pairing._manual.text()

        result: list[bool] = []
        phone = threading.Thread(target=lambda: result.append(companion.link.pair()))
        phone.start()
        assert _until(app, lambda: pairing._confirm.isVisible())
        assert len(pairing._code.text().replace(" ", "")) == 6
        pairing._match.click()
        phone.join(5)
        assert result == [True]
        assert _until(app, lambda: "Paired" in pairing._result.text())
        assert companion.service.status().paired
        assert _until(app, lambda: window._unpair.isEnabled())

        monkeypatch.setattr(
            qt.QMessageBox, "question", lambda *_a, **_k: qt.QMessageBox.StandardButton.Yes
        )
        window._unpair.click()
        assert not companion.service.status().paired
        assert "unpaired" in window._status.text()
        window._pair.click()  # pairing again: the old result mustn't stay on screen
        assert "unpaired" not in window._status.text()
        assert window._pairing is not None
        window._pairing.close()
    finally:
        window.close()
        qt_layout.settle(app)


def test_closing_the_pairing_window_refuses_a_waiting_phone(app: Any, companion: Companion) -> None:
    pairing = PairingWindow(None, companion.hooks())
    pairing.show()
    result: list[bool] = []
    phone = threading.Thread(target=lambda: result.append(companion.link.pair()))
    phone.start()
    assert _until(app, lambda: companion.service.status().pairing is PairingState.CONFIRM)
    pairing.close()
    phone.join(5)
    assert result == [False]
    assert not companion.service.status().paired
    qt_layout.settle(app)


def test_mismatched_codes_pair_nothing(app: Any, companion: Companion) -> None:
    pairing = PairingWindow(None, companion.hooks())
    pairing.show()
    result: list[bool] = []
    phone = threading.Thread(target=lambda: result.append(companion.link.pair()))
    phone.start()
    assert _until(app, lambda: pairing._confirm.isVisible())
    pairing._mismatch.click()
    phone.join(5)
    assert result == [False]
    assert _until(app, lambda: "Not paired" in pairing._result.text())
    pairing.close()
    qt_layout.settle(app)


def test_an_expired_offer_says_so(app: Any, companion: Companion) -> None:
    pairing = PairingWindow(None, companion.hooks())
    pairing.show()
    companion.clock.advance(121)
    assert _until(app, lambda: "expired" in pairing._result.text())
    assert not pairing._qr.isVisible()
    pairing.close()
    qt_layout.settle(app)


def test_without_a_running_companion_the_window_explains(app: Any) -> None:
    from anki_bully.integration.companion import CompanionError

    def refuse() -> None:
        raise CompanionError("Turn on the phone companion and save first.")

    hooks = CompanionHooks(
        status=lambda: None,
        begin_pairing=refuse,
        cancel_pairing=lambda: None,
        answer_confirmation=lambda _yes: None,
        unpair=lambda: None,
    )
    pairing = PairingWindow(None, hooks)
    pairing.show()
    assert "Turn on" in pairing._result.text()
    pairing.close()
    qt_layout.settle(app)


# -- The QR code ---------------------------------------------------------------------------------


def test_the_qr_image_is_the_codes_modules_in_black_and_white(app: Any) -> None:
    offer = PairingOffer(LAN_ADDRESS, 47800, 0.0, bytes(range(20)))
    uri = offer.to_uri()
    image = qr_image(uri)
    code = QrCode.encode_text(uri, QrCode.Ecc.MEDIUM)
    modules = code.get_size() + 2 * QR_BORDER
    assert image.width() == image.height()
    assert image.width() % modules == 0
    scale = image.width() // modules
    assert scale >= 3
    for my in range(-QR_BORDER, code.get_size() + QR_BORDER):
        for mx in range(-QR_BORDER, code.get_size() + QR_BORDER):
            x = (mx + QR_BORDER) * scale + scale // 2
            y = (my + QR_BORDER) * scale + scale // 2
            gray = qt.qGray(image.pixel(x, y))
            assert gray == (0 if code.get_module(mx, my) else 255), (mx, my)


# -- Layout and lifetime -------------------------------------------------------------------------


# Unicode line breaking never breaks between a hyphen and a digit ("-5"), so in
# "WWWW-2WWW-2WWW-…" every group sticks to the last: a random code like that once
# overflowed the window at large text on Windows CI. The window groups with spaces.
WORST_CODE_SECRET = base64.b32decode("WWWW" + "2WWW" * 7)


@pytest.mark.parametrize("text", [2.0, "windows-2.4x"])
def test_the_typed_code_wraps_between_groups(
    app: Any, companion: Companion, text: float | str, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = secrets.token_bytes  # the offer's secret comes from secrets.token_bytes(20)
    monkeypatch.setattr(
        secrets,
        "token_bytes",
        lambda n=32: WORST_CODE_SECRET if n == len(WORST_CODE_SECRET) else real(n),
    )
    original = app.font()
    app.setFont(qt_layout.sized_font(original, text))
    try:
        pairing = PairingWindow(None, companion.hooks())
        pairing.show()
        offer = companion.service.status().offer
        assert offer is not None
        assert offer.secret == WORST_CODE_SECRET
        pairing.dialog.resize(pairing.dialog.minimumWidth(), 400)
        app.processEvents()
        assert qt_layout.clipped(pairing.scroll_area) == []
        assert "WWWW 2WWW 2WWW" in pairing._manual.text()
        pairing.close()
        qt_layout.settle(app)
    finally:
        app.setFont(original)


@pytest.mark.parametrize("text", [1.0, 2.0, "windows-2.4x"])
def test_the_pairing_window_fits_small_screens(
    app: Any, companion: Companion, text: float | str
) -> None:
    original = app.font()
    app.setFont(qt_layout.sized_font(original, text))
    try:
        pairing = PairingWindow(None, companion.hooks())
        pairing.show()
        for width in (pairing.dialog.minimumWidth(), 700, pairing.dialog.minimumWidth()):
            pairing.dialog.resize(width, 400)
            app.processEvents()
        assert qt_layout.clipped(pairing.scroll_area) == []
        pairing.close()
        qt_layout.settle(app)
    finally:
        app.setFont(original)


def test_repeated_pairing_windows_leave_nothing_behind(app: Any, companion: Companion) -> None:
    for _ in range(10):
        pairing = PairingWindow(None, companion.hooks())
        pairing.show()
        app.processEvents()
        pairing.close()
        qt_layout.settle(app)
        assert qt_layout.kept_qt_objects(pairing) == []
