"""Headless end-to-end check of Phase 5 (analytics, saved timings, Focus Report) in a
real, isolated Anki.

Usage (macOS, installed Anki's bundled packages, Python 3.13):

    QT_QPA_PLATFORM=offscreen uv run -p 3.13 --no-project python \\
        tools/headless/run_phase5.py /Applications/Anki.app/Contents/Resources/app_packages \\
        /tmp/anki-bully-phase5 [render-folder]

Refuses to start Anki unless tools/headless/isolation.py can guarantee the
test instance can't talk to any other Anki (including yours) and uses a
throwaway base folder. The add-on is *copied* into that base, so its
``user_files`` (where analytics are stored) live in the base too. The
review uses scratch notes in the throwaway collection. With a render
folder, the Focus Report is saved as PNGs (light and dark). Headless runs
check behavior, not native appearance.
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
RENDER = Path(sys.argv[3]) if len(sys.argv) > 3 else None

from aqt import gui_hooks  # noqa: E402
from aqt.profiles import ProfileManager  # noqa: E402
from aqt.qt import QDialog, QTimer  # noqa: E402

ProfileManager.setDefaultLang = lambda self, idx: self.setLang("en_US")  # type: ignore[method-assign]

ADDON_DIR = BASE / "addons21" / "anki_bully"
shutil.rmtree(ADDON_DIR, ignore_errors=True)
copy_addon(ADDON_DIR)  # never your meta.json or user_files data
(ADDON_DIR / "meta.json").write_text(
    json.dumps(
        {
            "config": {
                "voice_volume": 0.0,
                "inactivity_threshold_seconds": 5,
                "adaptive_inactivity": False,
                "intervention_cooldown_seconds": 0,
                "analytics_enabled": True,
                "persist_adaptive_history": True,
            }
        }
    )
)
USER_FILES = ADDON_DIR / "user_files"

STEPS: list[tuple[int, Callable[[], None]]] = []
RESULTS: list[tuple[str, bool]] = []


def step(delay_ms: int = 400) -> Callable[[Callable[[], None]], Callable[[], None]]:
    def register(fn: Callable[[], None]) -> Callable[[], None]:
        STEPS.append((delay_ms, fn))
        return fn

    return register


def check(name: str, ok: bool) -> None:
    RESULTS.append((name, ok))
    print(f"[driver] {'PASS' if ok else 'FAIL'} {name}", flush=True)


def addon() -> Any:
    return sys.modules["anki_bully.integration.addon"]


def storage() -> Any:
    return sys.modules["anki_bully.core.storage"]


def bully_menu() -> Any:
    for action in aqt.mw.form.menuTools.actions():
        if action.text() == "Anki Bully":
            return action.menu()
    return None


def menu_action(prefix: str) -> Any:
    menu = bully_menu()
    menu.aboutToShow.emit()
    return next(a for a in menu.actions() if a.text().startswith(prefix))


def data_folder() -> Path | None:
    name = aqt.mw.pm.name
    found: Path | None = storage().profile_dir(USER_FILES, name, create=False)
    return found


def saved_sessions() -> list[Any]:
    folder = data_folder()
    if folder is None:
        return []
    report = sys.modules["anki_bully.core.report"]
    store = storage().AnalyticsStore(folder / storage().ANALYTICS_FILE)
    try:
        rows: list[Any] = store.sessions(report.DateRange(None, report.date.max))
    finally:
        store.close()
    return rows


@step(1200)
def startup() -> None:
    # A fresh base can show a first-run dialog (seen with aqt 25.7.5). While any Anki
    # window is in front, Anki Bully rightly pauses detection, so close it.
    for w in aqt.mw.app.topLevelWidgets():
        if isinstance(w, QDialog) and w.isVisible():
            print(f"[driver] closing startup dialog {w.windowTitle()!r}", flush=True)
            w.close()
    aqt.mw.activateWindow()
    texts = [a.text() for a in bully_menu().actions()]
    check("Focus Report in the menu", "Focus Report…" in texts)
    data = addon().profile_data()
    check("profile data open for the profile", data is not None and data.collecting)
    check("nothing stored before any session", data_folder() is None or not saved_sessions())


@step(500)
def start_review() -> None:
    col = aqt.mw.col
    model = col.models.by_name("Basic")
    for i in range(4):
        note = col.new_note(model)
        note["Front"], note["Back"] = f"scratch q{i}", f"scratch a{i}"
        col.add_note(note, col.decks.id("Default"))
    aqt.mw.moveToState("review")
    check("review session started", addon().active_controller().tracker.is_active)


@step(2500)
def answer_first() -> None:
    aqt.mw.reviewer._showAnswer()


@step(1500)
def grade_first() -> None:
    aqt.mw.reviewer._answerCard(3)


@step(7500)  # longer than the 5 s threshold: inactivity, and an in-app message
def after_idle() -> None:
    aqt.mw.reviewer._showAnswer()


@step(1000)
def grade_second() -> None:
    aqt.mw.reviewer._answerCard(3)


@step(1000)
def leave_review() -> None:
    aqt.mw.moveToState("deckBrowser")


@step(800)
def check_saved() -> None:
    rows = saved_sessions()
    check("one session saved", len(rows) == 1)
    if not rows:
        return
    row = rows[0]
    print(
        f"[driver] saved: total {row.total_seconds:.1f} s, attempts {row.review_attempts}, "
        f"incidents {row.incidents}, interventions {row.interventions}/"
        f"{row.interventions_confirmed} confirmed, status {row.status}",
        flush=True,
    )
    check("session complete", row.status.value == "complete")
    check("two review attempts", row.review_attempts == 2)
    check("inactivity incident recorded", row.incidents >= 1)
    check("intervention delivered and confirmed", row.interventions_confirmed >= 1)
    check(
        "time accounting reconciles",
        abs(sum(row.seconds.values()) - row.total_seconds) < 1e-6 and row.total_seconds > 10,
    )
    folder = data_folder()
    timings = folder is not None and (folder / storage().TIMINGS_FILE).exists()
    check("learned timings saved separately", timings)
    hidden = folder is not None and "user" not in folder.name.lower()
    check("data folder name hides the profile name", hidden)


@step()
def report_window() -> None:
    menu_action("Focus Report").trigger()
    window = addon().report_window()
    check("Focus Report opens from the menu", window is not None and window.is_open)
    sessions = window.report.totals.sessions if window.report else -1
    check("report shows the session (last 7 days)", sessions == 1)
    window.set_period(sys.modules["anki_bully.core.report"].Period.TODAY)
    check("today shows it too", window.report is not None and window.report.totals.sessions == 1)
    if RENDER is not None:
        RENDER.mkdir(parents=True, exist_ok=True)
        window.dialog.grab().save(str(RENDER / "anki-light.png"))


@step()
def dark_mode() -> None:
    from aqt.theme import Theme

    aqt.mw.set_theme(Theme.DARK)


@step()
def dark_check() -> None:
    window = addon().report_window()
    lightness = window.dialog.palette().window().color().lightness()
    check("report follows Anki's dark palette", lightness < 128)
    if RENDER is not None:
        window.dialog.grab().save(str(RENDER / "anki-dark.png"))
    from aqt.theme import Theme

    aqt.mw.set_theme(Theme.LIGHT)
    window.close()
    check("report window closed", addon().report_window() is None)


@step()
def settings_tab() -> None:
    menu_action("Settings").trigger()
    window = addon().settings_window()
    tabs = [window._tabs.tabText(i) for i in range(window._tabs.count())]
    check("settings has the Your data tab", "Yo&ur data" in tabs)
    check("data tab shows the storage folder", str(USER_FILES) in window._location.text())
    window.close()


@step()
def restore_timings() -> None:
    history = addon().timing_history()
    before = [tuple(history.samples(p)) for p in sys.modules["anki_bully.core.common"].TIMED_PHASES]
    # What a profile close and reopen does (in-process): save, forget, reopen, restore.
    addon()._close_profile_data()
    history.clear()
    addon().profile_data()
    after = [tuple(history.samples(p)) for p in sys.modules["anki_bully.core.common"].TIMED_PHASES]
    check("learned timings restored from disk", after == before and any(before))


@step()
def export_csv() -> None:
    # Through the Focus Report's own button and the real storage thread; only the
    # file dialog is replaced (it can't be clicked headless).
    actions = sys.modules["anki_bully.integration.data_actions"]
    target = BASE / "export" / "anki-bully-focus.csv"
    target.parent.mkdir(exist_ok=True)
    actions.choose_export_path = lambda _parent: target
    menu_action("Focus Report").trigger()
    window = addon().report_window()
    window._export()
    status = window._status.text()
    print(f"[driver] export said: {status!r}", flush=True)
    check("export reports success", status == f"Exported 1 session to {target.name}.")
    lines = target.read_text(encoding="utf-8").splitlines() if target.exists() else []
    check("exported CSV has the header and the session", len(lines) == 2)
    log = BASE / "logs" / "addons" / "anki_bully" / "anki_bully.log"
    logged = log.exists() and "Exported 1 session(s) to a CSV file." in log.read_text()
    check("export outcome is in the add-on log", logged)
    window.close()


@step()
def delete_data() -> None:
    addon().delete_analytics()
    folder = data_folder()
    remaining = [p.name for p in folder.iterdir()] if folder else []
    check("deleting removes the database and side files", remaining == ["timings.sqlite3"])
    addon().reset_learned_timings()
    remaining = [p.name for p in folder.iterdir()] if folder else []
    check("resetting removes saved timings", remaining == [])


@step()
def privacy() -> None:
    files = [p for p in USER_FILES.rglob("*") if p.is_file()]
    blob = b"".join(p.read_bytes() for p in files)
    clean = b"User 1" not in blob and b"scratch" not in blob
    check("nothing stored mentions the profile or cards", clean)


@step()
def quit_anki() -> None:
    failed = [name for name, ok in RESULTS if not ok]
    print(f"[driver] {len(RESULTS) - len(failed)} passed, {len(failed)} failed", flush=True)
    aqt.mw.unloadProfileAndExit()


def run_steps() -> None:
    def chain(i: int) -> None:
        if i >= len(STEPS):
            return
        delay, fn = STEPS[i]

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
