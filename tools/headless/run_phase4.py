"""Headless end-to-end check of the Phase 4 settings UI in a real, isolated Anki.

Usage (macOS, installed Anki's bundled packages, Python 3.13):

    QT_QPA_PLATFORM=offscreen uv run -p 3.13 --no-project python \\
        tools/headless/run_phase4.py /Applications/Anki.app/Contents/Resources/app_packages \\
        /tmp/anki-bully-phase4

Refuses to start Anki unless tools/headless/isolation.py can guarantee the
test instance can't talk to any other Anki (including yours) and uses a
throwaway base folder. Headless runs check behavior, not appearance or
sound: offscreen Qt has no system tray, and speech runs at volume 0.
"""

from __future__ import annotations

import json
import shutil
import sys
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

ProfileManager.setDefaultLang = lambda self, idx: self.setLang("en_US")  # type: ignore[method-assign]

addon_dir = BASE / "addons21" / "anki_bully"
shutil.rmtree(addon_dir, ignore_errors=True)
copy_addon(addon_dir)  # never your meta.json or user_files data
(addon_dir / "meta.json").write_text(
    json.dumps({"config": {"voice_volume": 0.0, "future_key": "kept"}})
)

STEPS: list[Callable[[], None]] = []
RESULTS: list[tuple[str, bool]] = []


def step(fn: Callable[[], None]) -> Callable[[], None]:
    STEPS.append(fn)
    return fn


def check(name: str, ok: bool) -> None:
    RESULTS.append((name, ok))
    print(f"[driver] {'PASS' if ok else 'FAIL'} {name}", flush=True)


def addon() -> Any:
    return sys.modules["anki_bully.integration.addon"]


def bully_menu() -> Any:
    for action in aqt.mw.form.menuTools.actions():
        if action.text() == "Anki Bully":
            return action.menu()
    return None


def menu_action(prefix: str) -> Any:
    menu = bully_menu()
    menu.aboutToShow.emit()
    return next(a for a in menu.actions() if a.text().startswith(prefix))


def lightness(widget: Any) -> int:
    return int(widget.palette().window().color().lightness())


@step
def dismiss_dialogs() -> None:
    for w in aqt.mw.app.topLevelWidgets():
        if isinstance(w, QMessageBox) and w.isVisible():
            w.close()
    check("menu installed", bully_menu() is not None)


@step
def open_from_menu() -> None:
    menu_action("Settings").trigger()
    window = addon().settings_window()
    check("settings window opens from the menu", window is not None and window.is_open)
    check("window is visible", window.dialog.isVisible())
    menu_action("Settings").trigger()
    check("second open reuses the same window", addon().settings_window() is window)
    tabs = [window._tabs.tabText(i) for i in range(window._tabs.count())]
    check(
        "five tabs",
        tabs == ["&Personality", "&Detection", "&Alerts", "Yo&ur data", "Pri&vacy"],
    )
    check(
        "follows Anki's light palette",
        lightness(window.dialog) == lightness(aqt.mw) and lightness(window.dialog) > 128,
    )


@step
def dark_mode() -> None:
    from aqt.theme import Theme

    aqt.mw.set_theme(Theme.DARK)


@step
def dark_mode_check() -> None:
    window = addon().settings_window()
    check("follows Anki's dark palette", lightness(window.dialog) < 128)
    from aqt.theme import Theme

    aqt.mw.set_theme(Theme.LIGHT)


@step
def previews() -> None:
    window = addon().settings_window()
    window._volume.setValue(0)
    window._test_voice()
    voice = window._status.text()
    check("voice preview runs (volume 0)", voice.startswith("Speaking a sample at 0%"))
    window._test_notification()
    note = window._status.text()
    check("notification preview reports results", "In-app notice shown." in note)
    print(f"[driver] notification preview said: {note!r}", flush=True)


@step
def save_alert_change() -> None:
    window = addon().settings_window()
    from anki_bully.core.messages import Personality

    window._personality_buttons[Personality.STRICT].setChecked(True)
    window._cooldown.setValue(20)
    check("save succeeds", window.save())
    stored = aqt.mw.addonManager.getConfig("anki_bully")
    check("saved personality", stored["personality"] == "strict")
    check("saved cooldown", stored["intervention_cooldown_seconds"] == 20)
    check("unknown key preserved", stored.get("future_key") == "kept")
    check("window closed after save", addon().settings_window() is None)


@step
def config_button() -> None:
    action = aqt.mw.addonManager.configAction("anki_bully")
    result = action()
    window = addon().settings_window()
    check("Add-ons → Config opens the settings window", result is True and window is not None)
    window.close()
    check("closing clears the window", addon().settings_window() is None)


@step
def enabled_toggle() -> None:
    menu_action("Enabled").trigger()
    off = aqt.mw.addonManager.getConfig("anki_bully")["enabled"] is False
    check("menu toggle turns the add-on off", off and addon().active_controller() is None)
    status = menu_action("Anki Bully is").text()
    check("menu shows it's off", status == "Anki Bully is turned off")
    menu_action("Enabled").trigger()
    check("menu toggle turns it back on", addon().active_controller() is not None)


@step
def breaks() -> None:
    menu_action("Take a 5-minute break").trigger()
    check("break status shown", menu_action("On a break").text().startswith("On a break: "))
    menu_action("End break").trigger()
    check("break ended", menu_action("No break").text() == "No break in progress")


@step
def quit_anki() -> None:
    failed = [name for name, ok in RESULTS if not ok]
    print(f"[driver] {len(RESULTS) - len(failed)} passed, {len(failed)} failed", flush=True)
    aqt.mw.unloadProfileAndExit()


def run_steps() -> None:
    def chain(i: int) -> None:
        if i >= len(STEPS):
            return

        def go() -> None:
            try:
                STEPS[i]()
            except Exception as exc:
                check(f"step {STEPS[i].__name__} raised {exc!r}", False)
            chain(i + 1)

        QTimer.singleShot(1200 if i == 0 else 400, go)

    chain(0)


gui_hooks.profile_did_open.append(run_steps)
sys.argv = anki_argv(BASE)
aqt.run()
