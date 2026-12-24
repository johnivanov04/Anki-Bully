"""Headless install, upgrade, disable/re-enable and removal test in real, isolated Ankis.

Usage (from the repository root):

    QT_QPA_PLATFORM=offscreen python tools/headless/run_install.py \\
        APP_PACKAGES BASE [--old-ref v0.2.0-commit]

``APP_PACKAGES`` is where Anki's Python packages live (for the installed
macOS app: ``/Applications/Anki.app/Contents/Resources/app_packages``; for a
pip install, its ``site-packages``). ``BASE`` must be a new folder: it becomes
a throwaway Anki base, created and checked by ``isolation.py``.

What it does, each stage in a fresh Anki process (like restarting Anki):

1. **install_old:** installs the v0.2.0 package (built from git) through
   ``addonManager.install()``, the code behind Tools → Add-ons → Install from
   file, into a fresh profile.
2. **configure_old:** v0.2.0 loads; saves non-default settings, a custom
   message and an unknown key.
3. **upgrade:** installs the current package over it.
4. **use_new:** the new version loads with every setting kept; turns on focus
   analytics and remembered timings, and reviews scratch cards.
5. **reinstall:** installs the current package again (a future update).
6. **verify_data:** settings, the recorded session and learned timings
   survived; disables the add-on.
7. **disabled:** Anki doesn't load it; re-enables it.
8. **reenabled:** loads again with its data; removes it.
9. **removed:** gone, and nothing is left in the add-ons folder.

Anki sends a replaced or removed add-on folder to the system Trash. Here
``send_to_trash`` is replaced by a deletion that refuses anything outside the
throwaway base, so the user's Trash (and everything else) is never touched.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tarfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
OLD_REF = "dcf33b0"
"""The commit released as v0.2.0 (desktop MVP)."""
MODULE = "anki_bully"
CUSTOM_MESSAGE = "Upgrade test: eyes on the card."
STAGES = (
    "install_old",
    "configure_old",
    "upgrade",
    "use_new",
    "reinstall",
    "verify_data",
    "disabled",
    "reenabled",
    "removed",
)


# -- Orchestrator --------------------------------------------------------------------------------


def build_packages(base: Path, old_ref: str) -> tuple[Path, Path]:
    sys.path.insert(0, str(REPO))
    from unittest import mock

    from tools import package_addon
    from tools.package_addon import build, check_archive

    packages = base.parent / f"{base.name}-packages"
    shutil.rmtree(packages, ignore_errors=True)
    old_tree = packages / "old-source"
    old_tree.mkdir(parents=True)
    archive = packages / "old.tar"
    subprocess.run(
        ["git", "archive", "-o", str(archive), old_ref, "anki_bully", "pyproject.toml"],
        cwd=REPO,
        check=True,
    )
    with tarfile.open(archive) as tar:
        tar.extractall(old_tree, filter="data")
    old = packages / "anki_bully-old.ankiaddon"
    new = packages / "anki_bully-new.ankiaddon"
    # The old version predates vendored code (Phase 6C), so only it is built and checked
    # without the vendored-file requirement; the new package is checked in full.
    with mock.patch.object(package_addon, "VENDORED", {}):
        build(old, old_tree / "anki_bully", old_tree / "pyproject.toml")
        old_version = check_archive(old)
    build(new)
    print(f"[install] old package: version {old_version} from {old_ref}", flush=True)
    print(f"[install] new package: version {check_archive(new)} (working tree)", flush=True)
    return old, new


def orchestrate(app_packages: str, base: Path, old_ref: str) -> int:
    sys.path.insert(0, str(REPO))
    from tools.headless.isolation import IsolationError, prepare_base

    if base.exists():
        print(f"[install] {base} already exists; use a new folder.", flush=True)
        return 3
    try:
        base = prepare_base(base)
    except IsolationError as exc:
        print(f"[install] NOT starting Anki: {exc}", flush=True)
        return 3
    old, new = build_packages(base, old_ref)
    passed = failed = 0
    for stage in STAGES:
        result = subprocess.run(
            [
                sys.executable,
                __file__,
                "--stage",
                stage,
                app_packages,
                str(base),
                str(old),
                str(new),
            ],
            capture_output=True,
            text=True,
            env=os.environ,
            timeout=300,
            check=False,
        )
        lines = [line for line in result.stdout.splitlines() if line.startswith("[")]
        for line in lines:
            print(f"  {stage}: {line}", flush=True)
        passed += sum("PASS" in line for line in lines)
        stage_failed = sum("FAIL" in line for line in lines)
        finished = any("stage done" in line for line in lines)
        if not finished:
            stage_failed += 1
            print(f"  {stage}: [driver] FAIL stage didn't finish (exit {result.returncode})")
            print(result.stderr[-2000:])
        failed += stage_failed
        if stage_failed:
            break
    print(f"[install] {passed} passed, {failed} failed", flush=True)
    return 0 if failed == 0 else 1


# -- One stage in a real Anki --------------------------------------------------------------------

RESULTS: list[tuple[str, bool]] = []


def check(name: str, ok: bool) -> None:
    RESULTS.append((name, ok))
    print(f"[driver] {'PASS' if ok else 'FAIL'} {name}", flush=True)


def run_stage(stage: str, app_packages: str, base: Path, old: Path, new: Path) -> None:
    sys.path.insert(0, app_packages)
    sys.path.insert(0, str(REPO))
    import aqt

    from tools.headless.isolation import anki_argv, isolate_or_exit

    _key, base = isolate_or_exit(aqt, base)
    import aqt.addons
    from aqt import gui_hooks
    from aqt.profiles import ProfileManager
    from aqt.qt import QDialog, QTimer

    ProfileManager.setDefaultLang = lambda self, idx: self.setLang("en_US")  # type: ignore[method-assign]
    trashed: list[str] = []

    def contained_trash(path: Any) -> None:
        target = Path(path).resolve()
        if base not in target.parents:
            raise RuntimeError(f"refusing to delete outside the test base: {target}")
        trashed.append(target.name)
        shutil.rmtree(target)

    aqt.addons.send_to_trash = contained_trash  # type: ignore[attr-defined]
    addon_dir = base / "addons21" / MODULE

    def manager() -> Any:
        return aqt.mw.addonManager

    def loaded() -> bool:
        return MODULE in sys.modules

    def has_menu() -> bool:
        return any(a.text() == "Anki Bully" for a in aqt.mw.form.menuTools.actions())

    def addon() -> Any:
        return sys.modules[f"{MODULE}.integration.addon"]

    def stored_config() -> dict[str, Any]:
        meta = json.loads((addon_dir / "meta.json").read_text(encoding="utf-8"))
        config: dict[str, Any] = meta.get("config", {})
        return config

    def data_files() -> list[str]:
        root = addon_dir / "user_files"
        return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())

    def install(package: Path) -> None:
        result = manager().install(str(package))
        check(f"installs {package.name}", type(result).__name__ == "InstallOk")
        check("installed folder is anki_bully", (addon_dir / "__init__.py").exists())

    def settings_kept() -> None:
        config = manager().getConfig(MODULE)
        check("personality kept", config.get("personality") == "strict")
        check("cooldown kept", config.get("intervention_cooldown_seconds") == 20)
        check("custom message kept", config["custom_messages"]["any"] == [CUSTOM_MESSAGE])
        check("unknown key kept", config.get("future_key") == "kept")

    steps: list[tuple[int, Callable[[], None]]] = []

    def step(delay: int = 400) -> Callable[[Callable[[], None]], Callable[[], None]]:
        def register(fn: Callable[[], None]) -> Callable[[], None]:
            steps.append((delay, fn))
            return fn

        return register

    @step(1200)
    def startup() -> None:
        for widget in aqt.mw.app.topLevelWidgets():
            if isinstance(widget, QDialog) and widget.isVisible():
                widget.close()  # a first-run dialog in a fresh base
        aqt.mw.activateWindow()

    if stage == "install_old":

        @step()
        def first_install() -> None:
            check("not installed yet", not addon_dir.exists() and not loaded())
            install(old)
            check(
                "old version is 0.2.0", manager().addonMeta(MODULE).get("human_version") == "0.2.0"
            )
            col = aqt.mw.col
            model = col.models.by_name("Basic")
            for i in range(4):
                note = col.new_note(model)
                note["Front"], note["Back"] = f"scratch q{i}", f"scratch a{i}"
                col.add_note(note, col.decks.id("Default"))

    elif stage == "configure_old":

        @step()
        def configure() -> None:
            check("v0.2.0 loaded", loaded() and sys.modules[MODULE].__version__ == "0.2.0")
            check("v0.2.0 has no analytics", f"{MODULE}.core.analytics" not in sys.modules)
            check("menu installed", has_menu())
            config = dict(manager().getConfig(MODULE))
            config.update(
                personality="strict",
                intervention_cooldown_seconds=20,
                custom_messages={"inactivity": [], "focus_loss": [], "any": [CUSTOM_MESSAGE]},
                future_key="kept",
            )
            manager().writeConfig(MODULE, config)
            check("settings stored", stored_config().get("personality") == "strict")

    elif stage == "upgrade":

        @step()
        def upgrade() -> None:
            install(new)
            check("old folder replaced (sent to the 'trash')", trashed == [MODULE])
            check("settings survive the install", stored_config().get("personality") == "strict")
            check("no analytics data yet", data_files() == ["README.txt"])

    elif stage == "use_new":

        @step()
        def new_loaded() -> None:
            check("new version loaded", f"{MODULE}.core.analytics" in sys.modules)
            settings_kept()
            config = manager().getConfig(MODULE)
            check("analytics off by default", config.get("analytics_enabled") is False)
            check("timings memory-only by default", config.get("persist_adaptive_history") is False)
            check("nothing stored until opted in", data_files() == ["README.txt"])
            config = dict(config)
            config.update(
                analytics_enabled=True,
                persist_adaptive_history=True,
                inactivity_threshold_seconds=5,
                adaptive_inactivity=False,
            )
            addon().save_config(config)
            aqt.mw.moveToState("review")

        @step(2500)
        def reveal() -> None:
            aqt.mw.reviewer._showAnswer()

        @step(1200)
        def grade() -> None:
            aqt.mw.reviewer._answerCard(3)

        @step(2500)
        def reveal_again() -> None:
            aqt.mw.reviewer._showAnswer()

        @step(1200)
        def grade_again() -> None:
            aqt.mw.reviewer._answerCard(3)

        @step(800)
        def leave() -> None:
            aqt.mw.moveToState("deckBrowser")

        @step(800)
        def recorded() -> None:
            files = data_files()
            check("analytics saved", any(f.endswith("analytics.sqlite3") for f in files))
            check("timings saved", any(f.endswith("timings.sqlite3") for f in files))
            check("salt created", "profile-key.salt" in files)

    elif stage == "reinstall":

        @step()
        def reinstall() -> None:
            before = data_files()
            install(new)
            check("analytics and timings survive an update", data_files() == before)
            check("settings survive an update", stored_config().get("analytics_enabled") is True)

    elif stage == "verify_data":

        @step()
        def verify() -> None:
            settings_kept()
            report_module = sys.modules[f"{MODULE}.core.report"]
            report = addon()._load_report(report_module.Period.ALL_TIME).report
            sessions = report.totals.sessions if report else -1
            check("recorded session still there", sessions == 1)
            history = addon().timing_history()
            restored = sum(
                history.count(p) for p in sys.modules[f"{MODULE}.core.common"].TIMED_PHASES
            )
            check("learned timings restored", restored >= 2)
            manager().toggleEnabled(MODULE, False)
            check("disabled", not manager().isEnabled(MODULE))

    elif stage == "disabled":

        @step()
        def disabled() -> None:
            check("disabled add-on isn't loaded", not loaded() and not has_menu())
            check("its data is kept", any(f.endswith("analytics.sqlite3") for f in data_files()))
            manager().toggleEnabled(MODULE, True)

    elif stage == "reenabled":

        @step()
        def reenabled() -> None:
            check("loaded again", loaded() and has_menu())
            settings_kept()
            report_module = sys.modules[f"{MODULE}.core.report"]
            report = addon()._load_report(report_module.Period.ALL_TIME).report
            check(
                "data intact after re-enabling", report is not None and report.totals.sessions == 1
            )
            # What Tools → Add-ons → Delete does: the hook first, then the removal.
            gui_hooks.addons_dialog_will_delete_addons(None, [MODULE])
            check("stops as soon as it's being removed", not has_menu())
            manager().deleteAddon(MODULE)
            check("removed (sent to the 'trash')", not addon_dir.exists() and trashed == [MODULE])

    elif stage == "removed":

        @step()
        def removed() -> None:
            check("not loaded after removal", not loaded() and not has_menu())
            leftovers = sorted(p.name for p in (base / "addons21").iterdir())
            check(
                "nothing left behind", MODULE not in leftovers and "files_backup" not in leftovers
            )

    @step()
    def done() -> None:
        failed = [name for name, ok in RESULTS if not ok]
        print(f"[driver] stage done: {len(RESULTS) - len(failed)} passed, {len(failed)} failed")
        aqt.mw.unloadProfileAndExit()

    def run_steps() -> None:
        def chain(i: int) -> None:
            if i >= len(steps):
                return
            delay, fn = steps[i]

            def go() -> None:
                try:
                    fn()
                except Exception as exc:
                    check(f"step {fn.__name__} raised {exc!r}", False)
                chain(i + 1)

            QTimer.singleShot(delay, go)

        chain(0)

    gui_hooks.profile_did_open.append(run_steps)
    sys.argv = anki_argv(base)
    aqt.run()


def main() -> int:
    args = sys.argv[1:]
    if args and args[0] == "--stage":
        _flag, stage, app_packages, base, old, new = args
        run_stage(stage, app_packages, Path(base), Path(old), Path(new))
        return 0
    old_ref = OLD_REF
    if "--old-ref" in args:
        index = args.index("--old-ref")
        old_ref = args[index + 1]
        del args[index : index + 2]
    app_packages, base = args
    return orchestrate(app_packages, Path(base).expanduser().resolve(), old_ref)


if __name__ == "__main__":
    sys.exit(main())
