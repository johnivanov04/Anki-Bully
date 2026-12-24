"""Headless end-to-end check of the phone companion (Phase 6C) in a real, isolated Anki.

Usage (macOS or Linux, installed Anki's bundled packages, Python 3.13):

    QT_QPA_PLATFORM=offscreen uv run -p 3.13 --no-project python \\
        tools/headless/run_companion.py /Applications/Anki.app/Contents/Resources/app_packages \\
        /tmp/anki-bully-companion

Refuses to start Anki unless tools/headless/isolation.py can guarantee the
test instance can't talk to any other Anki (including yours) and uses a
throwaway base folder.

A simulated phone (tests/companion_phone.py, synthetic events only) pairs
over real TLS-PSK with the listener inside Anki, on this computer's local
network address. Needs a local network address (Wi-Fi or Ethernet); without
one the companion reports itself unavailable, and so does this driver.
"""

from __future__ import annotations

import json
import shutil
import stat
import sys
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, str(REPO))

import aqt  # noqa: E402

from tools.headless.isolation import anki_argv, isolate_or_exit  # noqa: E402
from tools.package_addon import copy_addon  # noqa: E402

KEY, BASE = isolate_or_exit(aqt, Path(sys.argv[2]))

from aqt import gui_hooks  # noqa: E402
from aqt.profiles import ProfileManager  # noqa: E402
from aqt.qt import QMessageBox, QTimer  # noqa: E402

from tests.companion_phone import SimulatedPhone, parse_uri, wait_until  # noqa: E402

ProfileManager.setDefaultLang = lambda self, idx: self.setLang("en_US")  # type: ignore[method-assign]

addon_dir = BASE / "addons21" / "anki_bully"
shutil.rmtree(addon_dir, ignore_errors=True)
copy_addon(addon_dir)  # never your meta.json, user_files or recordings
# The simulated phone keeps the repository's protocol modules; Anki imports the copy.
for name in [m for m in sys.modules if m == "anki_bully" or m.startswith("anki_bully.")]:
    del sys.modules[name]
(addon_dir / "meta.json").write_text(
    json.dumps(
        {
            "config": {
                "mobile_companion": True,
                "voice_interventions": False,
                "os_notifications": False,
                "focus_loss_grace_seconds": 600,  # offscreen Anki isn't the active app
            }
        }
    )
)

STEPS: list[tuple[Callable[[], None], int]] = []
RESULTS: list[tuple[str, bool]] = []
PHONE = SimulatedPhone()
PAIRED: list[bool] = []


def step(delay_ms: int = 500) -> Callable[[Callable[[], None]], Callable[[], None]]:
    def register(fn: Callable[[], None]) -> Callable[[], None]:
        STEPS.append((fn, delay_ms))
        return fn

    return register


def check(name: str, ok: bool) -> None:
    RESULTS.append((name, ok))
    print(f"[driver] {'PASS' if ok else 'FAIL'} {name}", flush=True)


def addon() -> Any:
    return sys.modules["anki_bully.integration.addon"]


def status() -> Any:
    return addon().companion_status()


def credential_file() -> Path | None:
    found = list((addon_dir / "user_files" / "profiles").glob("*/companion.json"))
    return found[0] if found else None


def kinds() -> set[str]:
    controller = addon().active_controller()
    state = controller.tracker.distraction_state() if controller is not None else None
    return {k.value for k in state.active} if state is not None else set()


@step(1500)
def startup() -> None:
    for w in aqt.mw.app.topLevelWidgets():
        if isinstance(w, QMessageBox) and w.isVisible():
            w.close()
    s = status()
    check("companion service running", s is not None and s.running)
    if s is not None and s.problem:
        print(f"[driver] problem: {s.problem}", flush=True)
    check("nothing listens outside pairing and reviews", s is not None and not s.listening)
    check("no phone paired", s is not None and not s.paired)


@step()
def begin_pairing() -> None:
    addon().begin_companion_pairing()
    s = status()
    check("listening while pairing", s.listening)
    check("listening on a local address", s.address is not None and "127.0.0.1" not in s.address)
    offer = s.offer
    threading.Thread(
        target=lambda: PAIRED.append(PHONE.pair(parse_uri(offer.to_uri()), wait=20)), daemon=True
    ).start()


@step(1500)
def confirm() -> None:
    s = status()
    check("desktop asks to compare codes", s.pairing.value == "confirm")
    check("both screens show the same code", s.code == PHONE.shown_code)
    addon().answer_companion_confirmation(True)


@step(1500)
def paired() -> None:
    s = status()
    check("phone paired", PAIRED == [True] and s.paired)
    path = credential_file()
    check("key saved for this profile", path is not None and path.is_file())
    if path is not None and sys.platform != "win32":
        check("key file readable only by this user", stat.S_IMODE(path.stat().st_mode) == 0o600)
    check(
        "listener closed after pairing (not studying)", wait_until(lambda: not status().listening)
    )


@step()
def start_review() -> None:
    col = aqt.mw.col
    model = col.models.by_name("Basic")
    for front in ("Scratch phone 1", "Scratch phone 2"):
        note = col.new_note(model)
        note["Front"], note["Back"] = front, "back"
        col.add_note(note, col.decks.id("Default"))
    aqt.mw.moveToState("review")
    check("review session started", addon().active_controller().tracker.is_active)
    check("listening during the review", wait_until(lambda: status().listening))

    def connect() -> None:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                PHONE.connect()
                PHONE.wait_for("study", state="studying")
                return
            except Exception:
                time.sleep(0.3)

    connect()
    check("phone told to monitor", PHONE.monitoring_allowed())


@step(1200)
def connected() -> None:
    s = status()
    check(
        "connected, but monitoring not yet confirmed",
        s.connected and s.monitoring.value == "waiting",
    )
    PHONE.report_status("active")  # as the real app does once it can observe


@step(1000)
def monitoring() -> None:
    check("Android phone shown as monitoring", status().monitoring.value == "active")


@step()
def phone_use() -> None:
    check("phone event sent", PHONE.pick_up())


@step(1500)
def phone_use_detected() -> None:
    check("phone episode in the incident", "phone" in kinds())
    controller = addon().active_controller()
    engine = controller._interventions.engine if controller._interventions else None
    check(
        "one intervention for it", engine is not None and engine.memory.session_interventions == 1
    )


@step()
def phone_put_down() -> None:
    PHONE.put_down()


@step(1500)
def phone_cleared() -> None:
    check("phone episode ended", "phone" not in kinds())


@step()
def take_break() -> None:
    addon().start_break(60)


@step(1500)
def on_break() -> None:
    check("listener closed on a break", not status().listening)
    check("phone may not monitor on a break", not PHONE.monitoring_allowed())
    check("phone event refused on a break", not PHONE.pick_up())
    addon().end_break()


@step(1500)
def after_break() -> None:
    check("listening again after the break", status().listening)


@step()
def unpair() -> None:
    addon().unpair_companion()
    check("unpaired", not status().paired)
    path = credential_file()
    check("key file deleted", path is None or not path.exists())


@step(1000)
def unpaired_phone_refused() -> None:
    try:
        PHONE.connect()
        PHONE.wait_for("welcome", timeout=2)
        refused = False
    except Exception:
        refused = True
    check("old key refused", refused)


@step()
def leave_review() -> None:
    aqt.mw.moveToState("deckBrowser")


@step(1000)
def left() -> None:
    check("listener closed after the review", not status().listening)


@step()
def removal_tears_down() -> None:
    service = addon().companion()
    link = service._link if service is not None else None
    addon()._on_addons_will_delete(None, ["anki_bully"])
    check("removal stops the companion", addon().companion() is None)
    check("no network threads left", link is None or wait_until(lambda: link.threads_alive == 0))


@step()
def quit_anki() -> None:
    PHONE.close()
    failed = [name for name, ok in RESULTS if not ok]
    print(f"[driver] {len(RESULTS) - len(failed)} passed, {len(failed)} failed", flush=True)
    aqt.mw.unloadProfileAndExit()


def run_steps() -> None:
    def chain(i: int) -> None:
        if i >= len(STEPS):
            return
        fn, delay = STEPS[i]

        def go() -> None:
            try:
                fn()
            except Exception as exc:
                check(f"step {fn.__name__} raised {exc!r}", False)
            chain(i + 1)

        QTimer.singleShot(delay, go)

    chain(0)


gui_hooks.profile_did_open.append(run_steps)
sys.argv = anki_argv(BASE)
aqt.run()
