# v0.3.0 release readiness

Assessment for the first public desktop beta. The version is now 0.3.0
(prepared 2026-12-20); nothing has been tagged or published yet.

**Verdict: ready to publish as a beta.** No P0 issues are open, and every P1
found in this review is fixed and covered by regression tests. All ten CI
jobs pass on Linux, macOS and Windows against Anki 25.7.5 and 26.9.4 (run
[50653129494](https://github.com/johnivanov04/Anki-Bully/actions/runs/50653129494),
commit `03fc972`). Two conditions remain:
- **Disclose what's unchecked.** Windows and Linux haven't been checked by
  hand: speech, OS notifications and native look and behavior are
  unverified there. The README and every launch draft say so.
- **Re-run CI on the release commit.** It changes only the version and the
  docs, but CI must pass on it before tagging (RELEASE.md step 1).

Severity scale:
- **P0:** critical release blocker.
- **P1:** must be resolved before the beta.
- **P2:** acceptable, documented beta limitation.
- **P3:** future improvement.

## P0: critical

None found.

## P1: found in this review, all fixed

| # | Finding | Fix | Tests |
|---|---|---|---|
| 1 | **Updates and removal on Windows:** Anki moves `user_files` aside and deletes the add-on folder while Anki Bully still has its SQLite files open, which Windows refuses. That could make an update fail. | Anki's `addon_manager_will_install_addon` hook (documented for exactly this) now closes the files and holds saves until `addon_manager_did_install_addon`, or for at most 60 s. | `test_an_update_releases_open_files_and_holds_writes_until_done`, `test_writes_held_for_an_update_go_ahead_even_if_it_never_reports_back` |
| 2 | **Data folder recreated after removal (all platforms):** after Tools → Add-ons → Delete, the add-on keeps running until restart, and its next save recreated `user_files` in the removed location. | `addons_dialog_will_delete_addons` stops the add-on completely: the session is saved first, then hooks, timers and the menu are removed. | `test_removing_the_add_on_stops_it_before_its_folder_goes`; headless removal stage |
| 3 | **Reading could write:** with analytics off, opening the Focus Report on a damaged database set the file aside and created a new, empty one. | Reads open SQLite read-only (`mode=ro`). A damaged file is reported and left untouched; only a write sets it aside. | `test_reads_never_create_or_change_files`, `test_a_corrupted_database_is_set_aside_and_replaced_only_by_a_write`, `test_the_report_never_writes_with_analytics_off_even_for_a_corrupted_file` |
| 4 | **A failed export destroyed the file it was replacing:** a write error partway through deleted the CSV the user had chosen to overwrite. | The CSV is rendered in memory first, written in place (which keeps macOS's save-dialog permission), and the previous contents are restored on failure. | `test_a_failed_export_never_destroys_the_file_it_was_replacing` and 3 more |
| 5 | **A save already running finished after an opt-out or deletion:** queued saves were dropped, but one already executing could still commit. | Saves re-check inside the transaction just before committing and roll back. | `test_an_opt_out_during_a_running_write_rolls_it_back` (fails without the fix), `test_a_write_abandoned_at_commit_time_leaves_nothing` |
| 6 | **CI covered Linux only,** and the "Anki 25.7.5" environment actually ran Qt 6.12, not the Qt 6.9.1 Anki 25.07 ships. | CI matrix: Linux, macOS and Windows × Anki 25.7.5 (Qt 6.9.1) and 26.9.4 (Qt 6.11.2), pinned by `tools/ci/anki-*.txt`. Also a package job and a headless install-lifecycle job. | CI |
| 7 | **Packaging lacked safeguards:** no version check, validation, reproducibility or checksum. | `tools/package_addon.py`: checks that versions agree, the manifest is valid and modules compile; reproducible archives; `.sha256`; `--check`; `.gitattributes` for LF everywhere. | `tests/test_packaging.py` (14 tests) |
| 8 | **Markup in OS notifications on Linux:** most Linux notification servers render HTML in the body, so a custom message containing tags would be interpreted. | The body is escaped on Linux only (other platforms show plain text). | `test_linux_notification_bodies_are_escaped_and_others_untouched` |
| 9 | **Rich text from outside sources:** labels showing a chosen file name, a folder or a hand-edited config value were Qt "auto" text, so HTML in them would render. | Forced to plain text. | `test_labels_showing_outside_text_never_render_html` |
| 10 | **Windows CI and large text: content cut off in narrow windows.** Long check-box labels and rows of controls had fixed widths that Windows' larger text (or a large system font) pushed past the window. Report tiles could also stay in four columns, because columns were chosen from a page width that the columns themselves held up. | Long check-box labels wrap (`WrapCheckBox`), rows of controls stack when they don't fit (`Reflow`), long form labels go above their control, and the tab bars scroll. The minimum width stays compact; it's raised only for what can't wrap. Tiles reflow from the visible width. | `test_no_tab_is_clipped_at_the_minimum_size_with_large_text`, `test_every_qt_style_fits_large_text_at_the_minimum_size`, `test_repeated_resizing_never_clips`, `test_tiles_reflow_from_the_visible_width_with_large_text`, `test_repeated_resizing_keeps_the_most_columns_that_fit` (geometry checks, not pixel sizes) |
| 11 | **Windows CI: a data folder that's a file** read as "nothing stored" on Windows (`FileNotFoundError`) but "unreadable" elsewhere. | Checked explicitly; the same error on every platform. | `test_a_data_folder_that_isnt_a_folder_is_an_error_everywhere` |
| 12 | **Linux CI: segmentation fault building the settings window** (about 1 run in 10 of the window tests, reproduced in a container matching CI). The settings window kept its Save button, and both windows kept their scroll areas; PyQt can't tell when Qt deletes objects that Qt created (standard buttons, scroll bars), so a later window could get the stale Python object for a new widget at the same address. | Windows keep no Qt-created objects and drop all widget references when their dialog is destroyed (`release_when_destroyed`); signal handlers are bound methods, not closures. | `test_windows_keep_only_qt_objects_they_created`, `test_a_destroyed_window_holds_no_qt_objects`, `test_repeated_construction_and_destruction` (each fails on the old code); 0 crashes in 150 Linux runs, vs about 10% before |

Also fixed, in test tooling only:
- The isolation guard now also refuses folders named by `ANKI_BASE` and
  `XDG_DATA_HOME`.
- Headless drivers disable QtWebEngine's GPU, whose context is lost
  intermittently offscreen; that crashed Anki's own web views in some runs.

## P2: accepted, documented beta limitations

| Finding | Where documented |
|---|---|
| **Windows and Linux haven't been checked by hand.** CI covers them offscreen, which can't confirm speech, notifications or native rendering. | README → Platform compatibility; RELEASE.md step 3 |
| **Wayland:** whether switching to another app is detected is unverified. | ARCHITECTURE → Cross-platform notes |
| **OS notifications are experimental:** they need a system tray (stock GNOME has none, so they fall back to the in-Anki notice), and on macOS Qt uses a deprecated API. | README, settings tooltip |
| **Speech on Linux** needs speech-dispatcher. Without it, voice is turned off with a reason. | README → Troubleshooting |
| **AnkiWeb and file installs are separate copies;** installing both runs two copies. Anki's manifest `conflicts` can't prevent it, because the same package would then disable itself when installed from AnkiWeb. | README → Installation, ankiweb-instructions.md |
| **Installing a package over a symlinked development install** moves the repository's `user_files` out (developers only). | DEVELOPMENT.md |
| **Estimates:** focus is "no distraction detected"; the card on screen when detection settings change isn't counted; sessions over midnight count for their start day. | ANALYTICS.md, README |
| **Screen readers:** controls have accessible names and descriptions (tested), but VoiceOver, NVDA and Orca haven't been used by hand. | DEVELOPMENT.md rows 72, 78 |
| **On Linux without a notification server,** Qt falls back to its own balloon, where the escaping shows `&lt;` for messages containing `<`, `>` or `&`. | ARCHITECTURE → Cross-platform notes |
| **Network-share (UNC) data folders on Windows** are untested for read-only access. | ARCHITECTURE → Cross-platform notes |

## P3: future improvements

- Detect a second, duplicate Anki Bully install at runtime and warn.
- Run the headless install-lifecycle test on Linux and Windows CI too.
- Translations (the UI and messages are English only).
- Screenshots for the AnkiWeb listing (`docs/launch/screenshots.md`).
- A per-release record of manual verification results.

## Checked and found fine

- **Data loss:**
  - Upgrades keep settings, custom messages and unknown keys (`meta.json`),
    and analytics and timings (`user_files`). Verified with real
    `addonManager.install()` on Anki 25.7.5 and 26.9.4.
  - Deletion and reset can't resurrect records (queued and in-flight saves
    are both covered).
  - Profile switches flush to the right profile.
- **Performance:**
  - Ticks are O(1).
  - All SQLite work runs off the UI thread.
  - A checkpoint is written at most once a minute.
  - Report queries are bounded by date.
- **Runtime dependencies:** none beyond the standard library, `aqt` and
  PyQt6 (enforced by `test_no_third_party_runtime_dependencies`).
- **Installation:** a single `.ankiaddon` in the layout AnkiWeb expects (no
  top-level folder, no caches), `min_point_version` 250700, nothing to
  install separately.
- **Accessibility:**
  - Mnemonics or labelled buddies on every control.
  - Tooltips double as accessible descriptions.
  - The chart can be read with the keyboard.
  - No color-only information (distraction bars are hatched).
  - Windows fit small screens.
- **Misleading claims:** README, PRIVACY, the settings Privacy tab and the
  launch drafts were reviewed. Nothing claims measured attention, guaranteed
  productivity, phone detection or tested platforms that weren't tested.
- **Licensing:** the add-on is MIT and ships no third-party code. At runtime
  it uses Anki (AGPL-3.0-or-later) and the PyQt6/Qt Anki bundles. MIT is
  compatible with distributing alongside them. Development tools (pytest,
  Ruff, mypy) are MIT and not distributed.

## Privacy and security review (source code, not just scans)

| Guarantee | How it was checked |
|---|---|
| No camera, microphone, screen capture | AST test over every module (forbidden modules and Qt classes); no multimedia imports |
| Nothing about other apps, websites, keystrokes | The only focus signal is `applicationState()` and `activeWindow()` (Anki's own windows); no key event filters |
| No network or cloud | No network modules (AST test). No `QUrl`, `QDesktopServices`, web views or subprocesses anywhere in the add-on |
| No card content, card IDs or personal identifiers stored | Card IDs stay in the tracker's memory. Stored rows are timings, counts and a date (schema in ARCHITECTURE.md). Profile names are only hashed with a random salt. Tests scan stored bytes and logs for card IDs, profile names and message text |
| Logs | Every log call reviewed: counts, durations, fixed text and exception types; never message text, paths or names |
| Custom message injection | Escaped for Anki's tooltip and the settings examples; plain text for speech; escaped for Linux notifications; plain-text labels for outside text |
| File paths and symlinks | Fixed file names under `user_files/profiles/<hex key>/`. Exports go only to the file chosen in the save dialog. Packaging and test copies never follow symlinks |
| Profile isolation | One `ProfileData` per profile name, replaced on switch; tests cover isolation of data and timings |
| Git and release archives | `.gitignore` covers user data anywhere. Packages are built from an allowlist and validated, including from a dev install holding real data. Git history has never contained user data |
| Opt-in and independence | Both stores off by default (`config.json`), independent switches, tests for each combination |
| Opt-out and deletion | Queued saves dropped, a running save rolled back, nothing written after opting out or removing the add-on (tests fail without the fixes) |

## Verification status

| Kind | Status |
|---|---|
| Automated tests (CI) | **All ten jobs pass** on commit `03fc972`, run 50653129494: lint, types and tests on Python 3.12 and 3.13 (1,044 passed each); real Qt, offscreen, on ubuntu-latest, macos-latest and windows-latest × Anki 25.7.5 (Qt 6.9.1) and 26.9.4 (Qt 6.11.2) (1,124 passed on Linux and macOS; 1,127 passed and 2 skipped on Windows, which also checks the layout in its native `windows11` and `windowsvista` styles and skips 2 POSIX-permission tests); the package build; and the isolated install → upgrade → removal test (47 passed, macOS). |
| Automated tests (local) | Dev environment, Python 3.12 and 3.13; real Qt against both Anki versions on macOS; Anki 26.9.4 in an Ubuntu 24.04 container, repeated 150 times without a crash. |
| Headless, isolated real Anki | With the 0.3.0 version set, on Anki 25.7.5 and 26.9.4 (macOS): Phase 4 settings (21/21), Phase 5 analytics (26/26), and installing the 0.2.0 package → upgrading to 0.3.0 → reinstall → disable → re-enable → removal (47/47: the upgrade keeps settings, custom messages and unknown keys; analytics and learned timings saved by 0.3.0 survive reinstalling it) |
| Native manual | macOS with Anki 26.9.4 (by the maintainer, Phases 3–5.1). **Windows and Linux: not yet.** Speech, OS notifications and native look and behavior are unverified there; see RELEASE.md step 3 |
| Release package | `anki_bully-0.3.0.ankiaddon`, 115,837 bytes, 31 files, SHA-256 `7eacf29d410bb78d6d0d4d9167bb25ea761d09da65950278f96ac1617e9b5c7d`. Byte-identical when built from a clean clone, from a development folder holding real user data, and with Python 3.12 or 3.13 |
