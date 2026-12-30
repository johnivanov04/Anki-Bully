# CLAUDE.md

Guidance for AI coding agents working in this repository.

## Project

Anki Bully is a privacy-first Anki desktop add-on (Python, PyQt6 via `aqt.qt`)
that nudges users back to focus during reviews. Future companion mobile apps
will live under `mobile/`. Read `docs/ARCHITECTURE.md` and `docs/PRIVACY.md`
before making design changes.

Current version: **0.3.0** on `main` (0.4.0b1 on `feature/mobile-companion`, the
Card Bully tester build; see `CHANGELOG.md`). 0.3.0 is the first public desktop
beta: Phases 0–5.1 plus release engineering. It's prepared but not yet
tagged or published (`docs/RELEASE.md`). Publication is postponed for
**Phase 5.2B, natural voice playback** (in progress, version stays 0.3.0;
distribution of recordings blocked until Resemble AI grants permission, see
`docs/VOICE.md`). Don't tag, publish or post anywhere unless asked.
Current phase: **Phase 4, settings interface (done; 4.1 layout polish done).** A native Qt
settings window (Tools → Anki Bully → Settings…, Add-ons → Config) edits the
same validated config. Built on **Phase 3.1, intervention reliability.** The add-on
detects inactivity (adaptive per-phase thresholds) and application focus
loss, groups them into incidents, and intervenes with personality messages
through an in-app notice, optional OS notifications and optional local
speech. The intervention engine is level-triggered (re-evaluated every tick
against the current distraction state), with a global cooldown, cooldown
recovery, optional persistent reminders and optional escalation. Break mode
lives in Tools → Anki Bully. Do not implement later-phase features unless explicitly
asked: mobile communication and apps (6-8), public release (9). Roadmap
(December 2026): Phase 7 is the iPhone app, 7.1 physical-device reliability,
8 TestFlight and App Store preparation, 9 public release; Android is
deferred indefinitely.
**Phase 8A** (release preparation, same branch) adds `mobile/ios/release/`
(naming, App Store text and compliance, TestFlight plan), the entitlement
request package, `site/` (privacy policy and support pages for GitHub Pages,
not published), icon concepts, `archive.sh` and an accessibility audit.
**Phase 8B** (same branch) sets the beta: the iPhone app's public name is
**Card Bully** (the add-on stays Anki Bully; identifiers, targets and the
protocol keep their names), versions 0.4.0b1 (add-on, this branch only; `main`
stays 0.3.0) and 0.4.0 (iPhone), and strict focus is compiled out of the iPhone
app (`Features.strictFocus`; clean-up of an old block stays). Don't turn it back
on without device verification of blocking clean-up and a privacy policy update.
Nothing is submitted, uploaded or published; unperformed iPhone tests stay
"not performed", and `mobile/ios/release/TESTFLIGHT.md` §4 gates any other
tester on them.
Phases 6A (research, isolated prototype) and 6B (device spikes) are on
branch `feature/mobile-companion`: see `docs/MOBILE.md` and
`docs/MOBILE-6B.md`. **Phase 6C** (same branch) adds the desktop side of
the phone companion to the add-on, off by default (`docs/MOBILE.md` §15);
the iPhone app (**Phase 7**) is in `mobile/ios/` (Swift; built with
XcodeGen and Xcode, never imported by the add-on or packaged; see
`mobile/ios/README.md`). `mobile/prototype/` and `mobile/spikes/` are
development-only and never imported by `anki_bully/` or packaged. It needs
Python 3.13: `uv run -p 3.13 --no-project --with pytest pytest
mobile/prototype`. It sets no `SSLContext` properties, because Anki patches
`ssl` (see MOBILE.md §5.3). See `docs/ROADMAP.md` (ten phases).

## Commands

Use the project venv (`.venv`, Python 3.12):

```bash
source .venv/bin/activate
python -m pip install --group dev   # first time only
ruff check .                         # lint
ruff format .                        # format (CI runs --check)
mypy                                 # strict type check (anki_bully + tests)
pytest                               # tests; no Anki install required
```

The Qt settings-dialog tests (`tests/test_settings_dialog_qt.py`) skip
without `aqt`. To run them, use an environment with `--group anki` installed
and `QT_QPA_PLATFORM=offscreen pytest` (CI does this in its `anki-api` job).

Run all four before reporting work as done.

## Architecture rules

- `anki_bully/core/` is pure Python. It must **never** import `aqt`, `anki`,
  `PyQt5` or `PyQt6`. `tests/test_architecture.py` enforces this.
- `anki_bully/integration/` is the only place that touches Anki. Keep it thin,
  import `aqt` types under `TYPE_CHECKING`, and accept `mw` as a parameter so
  it can be tested with fakes.
- `anki_bully/__init__.py` must stay side-effect free outside Anki (when `aqt`
  is missing or `aqt.mw is None`).
- Use relative imports inside `anki_bully/`. AnkiWeb installs the folder under
  a numeric ID, so the package name is not stable at runtime. Pass `__name__`
  to `mw.addonManager` APIs.
- Import Qt only via `from aqt.qt import ...`, never from `PyQt6` directly.
  Sole exceptions (`aqt.qt` re-exports neither): `PyQt6.QtTextToSpeech` in
  `integration/delivery.py`, and `PyQt6.QtMultimedia` (only `QMediaPlayer`,
  `QAudioOutput` and a default-constructed `QAudioDevice`, meaning "the
  current default output"; a test forbids capture and device-listing
  classes) in
  `integration/voice.py`. Both are imported lazily and treated as
  unavailable on `ImportError`.
- No third-party runtime dependencies. Anki bundles everything the add-on can
  rely on. Sole exception: `anki_bully/vendor/qrcodegen.py` (MIT, vendored
  byte-identical; the packager checks its SHA-256). Never edit it; to
  update it, replace the file and its hash in `tools/package_addon.py` and
  record the provenance in `vendor/__init__.py`.
- Code must run on Python 3.12 (dev) and 3.13 (bundled with Anki 25.07+).
- Keep `config.json`, `AddonConfig` defaults and `config.md` in sync (tested).
- Timing logic takes an injected `Clock`. Tests use `tests.fakes.FakeClock`
  and `FakeTimerFactory` and never `sleep()`.
- Analytics follow the measurement contract in `docs/ANALYTICS.md`; change
  the document first. Analytics only observe: the controller reports to its
  `SessionObserver` after detection has handled an event, and the dispatcher
  reports deliveries (never text). Analytics never feed back into detection,
  interventions or scheduling, and their failures are logged, never raised.
- `core/storage.py` is the only module that touches files (a test enforces
  it). All SQLite access runs on the profile's storage `Worker`, never on
  the UI thread; the UI waits for reads with a timeout. Both stores are
  opt-in, per profile, under `user_files/profiles/<salted key>/`.
- Analytics and timing writes capture a write generation; opting out,
  deleting and resetting bump it so queued writes are dropped. User actions
  (export, delete, reset) go through `ProfileData._action`, which logs the
  outcome; a timeout means "still running", never "failed". Export writes
  exactly the path from the save dialog (never rename it).
- Build packages with `tools/package_addon.py` (allowlist); never zip the
  folder by hand. With a symlinked dev install, `anki_bully/user_files`
  holds real user data.
- Every `DistractionKind` needs analytics columns (and a schema migration).
  Bump `ANALYTICS_SCHEMA_VERSION` / `TIMINGS_SCHEMA_VERSION` and add a
  `migrations` entry for any schema change; never modify a newer database.
- Tests get a temporary add-ons folder and inline storage from
  `tests/conftest.py`; never point a test at the repository's `user_files`.
- Add-on-manager hooks (`addon_manager_will_install_addon`,
  `addon_manager_did_install_addon`, `addons_dialog_will_delete_addons`) live
  in `addon.py`, registered by `setup()` and removed by `teardown()`: before
  an update, release files and hold writes (Windows); on removal, tear down
  completely.
- Reads (`create=False`) open SQLite read-only and must never write;
  corruption recovery and migrations happen only on writes. Writes pass
  `keep=` so an opt-out or deletion during a running write rolls it back.
  Exports go through `write_file_safely` (in place, previous contents
  restored on failure).
- Headless real-Anki drivers: `run_phase4.py`, `run_phase5.py`,
  `run_install.py` (install/upgrade/removal), `run_voice.py` (playback),
  `run_companion.py` (phone companion). All go through the isolation
  guard, which also disables QtWebEngine's GPU for stability.
- Review hook callbacks live on `ReviewSessionController`. Register and remove them
  only in `integration/addon.py` (`_register_hooks`/`_unregister_hooks`), and
  update the hook table in `docs/ARCHITECTURE.md` plus
  `tests/fakes.FakeGuiHooks` when adding one. Verify new hook signatures
  against the minimum supported Anki (25.07) source.
- Hook callbacks must stay O(1) and never block the UI thread. Observe only:
  never use filters that alter scheduling (e.g. `reviewer_will_answer_card`).
- `setup()` must stay safe to call repeatedly (it tears down first). That
  includes the Qt `applicationStateChanged` connection.
- Detection emits `DistractionEvent`s. Consumers must act only on
  `new_incident` events so one distraction period is never acted on twice.
  New detectors add a `DistractionKind` and call
  `ReviewSessionTracker.record_distraction()`.
- Adaptive parameters (`AdaptiveSettings`) are provisional. Change them only
  with a documented reason, and keep `docs/ARCHITECTURE.md` in sync.
- Interventions are decided by `core/interventions.py` from
  `ReviewSessionTracker.distraction_state()` on every tick (never from a
  queue of past events), and delivered by `integration/interventions.py`.
  Keep incidents (distraction periods), detector episodes and interventions
  (messages) distinct; see `docs/ARCHITECTURE.md`. State that must survive
  reconfiguration goes in `InterventionMemory`, owned by `addon.py`. Every delivery channel must be
  non-fatal and must never take keyboard focus, raise Anki, or use modal
  dialogs. Never log message text (custom messages are user content); log
  exception types, not exception messages, from delivery failures.
- Built-in messages follow the content rules in `core/messages.py` (tested):
  contextually accurate per distraction kind, phase-neutral, Ruthless only
  by explicit choice, no slurs, threats or self-harm. Escalation never
  changes the personality.
- Breaks suspend detection via `ReviewSessionTracker.suspend_detection()`;
  phases overlapping a break are `excluded_break`. Break state lives in
  memory in `integration/addon.py`, survives reconfiguration, and is
  cancelled on profile close and when disabled.
- Settings UI: `core/settings.py` holds the model (draft, validation,
  serialization via `config_to_raw`, unknown-key preservation, conflict
  detection, message previews, personality and privacy text);
  `integration/settings_dialog.py` only binds native widgets to it. Never
  duplicate the message library or config ranges in the UI (use
  `NUMBER_RANGES`). Never set colors or style sheets in the dialog (a test
  enforces it), so Anki's light/dark palette applies. The dialog uses
  composition (holds a `QDialog`), not subclassing, to keep strict mypy
  clean with and without `aqt`. Keep visible descriptions to one short line
  (`_note`); put details in `_tip`, which sets both the tooltip and the
  accessible description. Use `_section` headings, not group boxes, and keep
  `fit_size` so the window fits small screens. Keep the tab widget out of
  document mode (it hides the selected tab on macOS).
- Qt windows must survive any width, font and style: in pages, use
  `layout.WrapCheckBox`, `WrapRadioButton`, `WrapComboBox` and
  `WrapPushButton` (never the plain Qt classes), put rows of controls in a
  `layout.Reflow`, and make labels and headings wrap (a test enforces it).
  Dialogs install `layout.FitChrome`. Never fix pixel widths to make text fit.
  Layout tests assert geometry (`tests/qt_layout.clipped`), never pixel
  sizes or column counts, which differ per platform.
- Never keep Python references to objects Qt created itself (standard
  buttons from `QDialogButtonBox.button()`, scroll bars, viewports): PyQt
  can't tell when Qt deletes them, and a stale wrapper corrupts memory when
  reused (a Linux CI crash). Windows call
  `layout.release_when_destroyed`; connect signals to bound methods, not
  closures that capture widgets. Test helpers must not create reference
  cycles that hold widgets either.
- Never use `findChildren`/`findChild` in the add-on (a test enforces it):
  PyQt filters children by their Python wrapper's type, so a stale wrapper
  left by anything in Anki's process passes for a widget (a Windows CI access
  violation: a `QScrollBar` wrapper on what was by then a `QBoxLayout`). Keep
  references to the widgets you create (`scroll_with_more` returns its
  scroll area), use `QDialogButtonBox.buttons()` for a box's buttons. Tests
  don't search either (a test enforces it): they use the windows' references
  (`qt_layout.scroll_areas`, `button_box`, `all_widgets`) and walk layouts
  (`qt_layout.laid_out`). The one exception is the detector
  `qt_layout.mistyped_children`, which calls only `QObject` methods.
- Saving settings goes through `addon.apply_config()`: unchanged → no-op;
  only non-tracking settings → `controller.replace_interventions()` (no
  session restart); `TRACKING_FIELDS` changed → reinstall with Phase 3.1
  carry-over. Keep `TRACKING_FIELDS` accurate when adding settings.
- Previews (`integration/previews.py`) go straight to the shared delivery
  channels, never through the engine or tracker. The speech engine and tray
  icon are shared, owned by `addon.py`, and released only in `teardown()`.
- Headless real-Anki runs must use `tools/headless/isolation.py`
  (`isolate_or_exit`) before `aqt.run()`; never launch Anki in a way that
  could message the user's running instance or use their data folder.
- Speech must never overlap: `QtSpeaker` stays busy until Qt reports
  completion or a conservative length estimate runs out, and explicitly
  stops an utterance whose end was never confirmed before the next.
- Voice timing (Phase 5.2C): a clip past its deadline is stopped before
  anything else plays; a system utterance whose end wasn't confirmed is
  stopped before a recording (`QtSpeaker.stop_unconfirmed`); deadline
  callbacks carry the clip's number (Anki retries a single-shot
  `progress.timer` during a progress window and `stop()` can't cancel it);
  card audio stops the channel without advancing to the next part; each clip
  selects the current default output device. Test fakes record overlaps in
  `FakeClipPlayer.overlaps` (checked after every test), because the add-on
  catches exceptions from `play()`.
- Recording production (offline, not run until permission): `tools/voices/
  production.py` (stdlib only at import, so it runs in the voice lab's
  Python 3.11) plans jobs, checks takes, applies reviews by SHA-256 and
  exports; `tools/voices/generate_library.py` runs in `voice-lab/.venv`.
  Outputs stay in `voice-lab/production/` (ignored). For intermittent test
  failures use `tools/repeat_tests.py`, which keeps every run's full log.
- Natural voice (Phase 5.2B, see `docs/VOICE.md`): every spoken message goes
  through the shared `VoiceChannel`; recordings are looked up by
  `core/voice.clip_key` (personality + exact text), so changed text never
  plays a stale clip. Never generate audio at runtime. Deliver Qt
  Multimedia signals deferred (`QTimer.singleShot(0)` plus a generation
  check); calling `stop`/`setSource` inside a signal crashes Qt 6.11.
  Never call `av_player` methods; only observe `current_player` and
  `av_player_did_begin_playing` (a test enforces it). Recordings live in
  `anki_bully/voices/` (gitignored); only voices in `APPROVED_VOICES` whose
  index says `approved` are packaged. Never commit Turbo recordings or add a
  voice to `APPROVED_VOICES` until permission is confirmed. Tests use
  synthetic tones (`tests/voice_fixtures.py`).
- Phone companion (Phase 6C, off by default): only
  `integration/companion_link.py` may import `socket`/`ssl`, and it may only
  listen on the local-network address (a test enforces both). Never add
  outbound connections, discovery broadcasts or global `ssl` changes; build
  a fresh stdlib `SSLContext` per connection (Anki patches `ssl`). Network
  threads never touch Qt or Anki: signals go through the service's bounded
  queue and `mw.taskman.run_on_main`, tagged with the study generation. The
  listener runs only while pairing or studying off a break. Keep the
  protocol in `core/companion_protocol.py` (schemas that can't carry app
  names, URLs or text), pairing secrets and the key out of logs, config and
  analytics, and the credential in `core/storage.py`. Android phone use is
  a `DistractionKind.PHONE` episode; iPhone usage thresholds are point
  events (`InterventionEngine.nudge`): no incident, no duration, dropped
  rather than queued. The desktop never controls phone app blocking.
- Speech and OS notifications are local only. Never run a shell or
  subprocess with message text.
- Prefer polling public state (`applicationState()`, `activeWindow()`,
  `av_player.current_player`) over patching Anki internals.
- Tests that advance time through the controller must tick the fake timer
  (`FakeAnki.wait`, `Harness.idle`). A clock jump without ticks simulates a
  busy Anki (poll gap).
- Keep the version in sync across `pyproject.toml`, `anki_bully/__init__.py`
  and `manifest.json` (tested), and record changes in `CHANGELOG.md`.

## Privacy rules (non-negotiable)

- Never use webcam, microphone, screen capture, keylogging, or OS-wide
  app/URL tracking.
- Never store or log card/note content, deck names, or other personal data.
  Logs and analytics hold only timings, counts and event types. Card IDs may
  be held in memory to de-duplicate events but must never be logged
  (`test_logs_contain_no_card_ids`).
- Focus detection may only ask whether *Anki* is the active application.
  Never read other applications' names, window titles or URLs.
- The adaptive timing history is bare durations, in memory unless the user
  turns on `persist_adaptive_history` (then saved per profile; turning it
  off deletes the saved copy). The in-memory copy is
  cleared on profile close and when disabled.
- No network calls except the phone companion's local listener (off by
  default; accepts only the explicitly paired phone on the local network).
  No outbound connections, no mandatory cloud services, and no telemetry.
- Persistent data goes in `anki_bully/user_files/` only. Never write to the
  user's Anki collection.

## Safety

- Do not modify the user's Anki profile or collection
  (`~/Library/Application Support/Anki2`) or install packages globally.
- `anki_bully/meta.json` is the user's own config written by Anki; it is
  gitignored and must never be committed.
- Do not commit or push unless asked.

## References

- Add-on docs: https://docs.ankiweb.net/addons/ (formerly addon-docs.ankiweb.net)
- GUI hooks: https://github.com/ankitects/anki/blob/main/qt/tools/genhooks_gui.py
