# Changelog

All notable changes to Anki Bully. Versions follow
[semantic versioning](https://semver.org/); the version is kept in sync across
`pyproject.toml`, `anki_bully/__init__.py` and `anki_bully/manifest.json`.

## 0.4.0b1, unreleased: Phase 8B, Card Bully beta preparation (branch `feature/mobile-companion`)

The tester build of the add-on for the Card Bully iPhone beta. Not published,
tagged or uploaded; `main` stays 0.3.0. No new features.

### Changed

- Version 0.4.0b1 (add-on) and 0.4.0 (iPhone app), so beta reports can be told
  apart from the 0.3.0 desktop beta.
- The iPhone app's public name is **Card Bully** (App Store name, home screen,
  in-app text, `site/`); the add-on stays Anki Bully. Bundle identifiers,
  targets, module names and the pairing protocol are unchanged.
- Strict focus (app blocking) is compiled out of the iPhone beta
  (`Shared/Core/Features.swift`): the app, the scheduler and the shield store
  each refuse to start a block. A block left by an earlier development build can
  still be stopped and still ends on schedule or when Screen Time access is off.
- The iPhone app declares `ITSAppUsesNonExemptEncryption = NO` (it uses only
  Apple's own encryption); `archive.sh` checks it, the icon and that strict focus
  is off, and `--export` checks Family Controls in both distribution profiles.
- App icon: concept A, "The Glare".
- The add-on's settings and config help name the Card Bully iPhone app.
- The phone app's pairing instructions now include saving the setting first, and
  the support page says "Codes match" is chosen in Anki.
- Final App Store text, entitlement request, TestFlight plan (gate V1–V3:
  reminders, Stop, breaks), privacy policy and support pages for the beta scope.

### Fixed

- The pairing window's typed code could run past the window's edge at large
  text sizes: text never breaks between a hyphen and a digit, so a random code
  like `WXYZ-2ABC-3DEF-…` formed one long unbreakable run (found by Windows CI).
  The code is now shown in groups separated by spaces; the phone accepts either.
- The pairing window names the Card Bully iPhone app.

## Unreleased: Phase 8A, iPhone release preparation (branch `feature/mobile-companion`)

Preparation only: nothing submitted to Apple, uploaded, published or renamed.
No new features; the desktop add-on's behaviour is unchanged.

### Added

- `mobile/ios/release/`: name research (`NAMING.md`), App Store text and
  compliance answers (`APP-STORE.md`: age rating, App Privacy, export compliance,
  review notes), and the TestFlight plan with a verification gate before any other
  tester (`TESTFLIGHT.md`).
- `mobile/ios/ENTITLEMENT-REQUEST.md`: the Family Controls (Distribution) request
  for the permanent identifiers, with form answers and submission steps.
- `site/`: privacy policy, support and landing pages for GitHub Pages (not
  published).
- `mobile/ios/branding/`: three app icon concepts and `make_icon.sh`.
- `mobile/ios/archive.sh` and `ExportOptions.plist`: a Release archive from a clean
  build with entitlement and debug-code checks and a manifest; two archives of the
  same commit had identical unsigned executables.
- iPhone accessibility audit (`UITests/`, `Tools/audit.sh`) on every screen in light
  and dark mode at default and largest text, and 6.9-inch App Store screenshots
  (`Tools/screenshots.sh`).
- A packaging test: the desktop package contains the phone companion and none of
  the iPhone app, prototypes, tools or local data.

### Changed

- The iPhone app's About section says it's an independent, unofficial companion,
  not affiliated with Anki or Ankitects.
- `docs/PRIVACY.md` describes the iPhone app as built.

## Unreleased: Phase 7, iPhone companion app (branch `feature/mobile-companion`)

Development only: not part of the add-on, its package or any release. The
desktop add-on is unchanged.

### Added

- `mobile/ios/`: a SwiftUI iPhone app and DeviceActivity monitor extension
  (iOS 17.4+, XcodeGen spec), using the existing protocol v1 and pairing:
  QR or typed code, the six-digit comparison, reconnection, unpairing.
  The device key lives in the Keychain (this device only).
- Accountability monitoring: started on the iPhone for 15, 30, 60 or 120
  minutes while Anki reviews; cumulative-use thresholds at 10, 30, 60, 120
  and 180 s, each reported once to the bound review session; dropped (never
  queued) during breaks or when Anki can't be reached; a new or ended review
  session stops the schedule; Stop ends it at once.
- Optional strict focus: phone-only app blocking for a chosen time, lifted at
  its end or by Stop; launch-time clean-up of anything past its end.
- 70 XCTest unit tests (protocol vectors from the desktop code, pairing,
  Keychain, state file locking, thresholds, races, blocking, clean-up,
  privacy) and `Tools/desktop_interop.py`, 37 checks of the Swift client
  against the production desktop listener.
- `mobile/ios/README.md` (build, install, entitlements, Phase 7.1 checklist)
  and `mobile/ios/ENTITLEMENT-REQUEST.md` (draft, not submitted).

- Phase 7.1: `mobile/ios/generate.sh` sets the bundle prefix
  (`ANKIBULLY_BUNDLE_PREFIX`, default `dev.ankibully`) for the bundle IDs,
  App Group and keychain group. Development-signed and installed on one
  physical iPhone with the permanent prefix; pairing, typed code, refusal,
  Screen Time authorization, app selection and unpairing passed. The
  threshold, session lifecycle, strict focus, long-session and accessibility
  checks were **not performed** (recorded in `mobile/ios/README.md`).

### Changed

- Roadmap: Phase 7 is the iPhone app, 7.1 physical-device reliability, 8
  TestFlight and App Store preparation, 9 public release. Android is deferred
  indefinitely.

## Unreleased: Phase 6C, desktop phone companion (branch `feature/mobile-companion`)

The desktop side of the phone companion, in the add-on and **off by
default**. No phone app exists yet (Phases 7–8). The version stays 0.3.0.
Design and as-built notes: `docs/MOBILE.md` §15.

### Added
- **Phone companion setting** (Settings → Detection → Phone companion):
  turn on, Pair phone…, Unpair, and a status line that tells paired,
  connected and monitoring apart, with what each platform can report.
  New config keys `mobile_companion` (off) and `mobile_companion_port`
  (47800).
- **Pairing window:** a QR code, or a typed code and address, valid once for
  2 minutes; a six-digit code to compare on both screens; a countdown. QR
  codes come from the vendored `qrcodegen` 1.8.0 (MIT), checked by SHA-256
  when packaging.
- **Local TLS listener** (`integration/companion_link.py`): TLS 1.2
  ECDHE-PSK-CHACHA20 with a fresh key exchange and context per connection,
  local-network peers only, at most 4 connections, 1 KiB frames, 20 frames/s,
  5 s handshakes and throttling after repeated failures. It runs only while
  pairing or during a review session off a break, and closes on breaks,
  session end, turning the setting off, profile switch, add-on update and
  quit. Unpair revokes the key and closes a live connection at once.
- **Protocol, pairing and hub** in `core/` (consolidated from the 6A–6B.1
  prototype): versioned schemas that can't carry app names, URLs or text;
  replay, duplicate and wrong-session rejection; leases and heartbeats;
  one phone per profile.
- **Android phone use** as a third detector (`DistractionKind.PHONE`):
  episodes open or join the existing incident, so phone use plus
  inactivity is still one message; they end on "cleared", a confirmed
  screen-off, or the phone becoming unavailable (never counted as focus).
- **iPhone usage totals** as one-off reminders through the shared cooldown,
  dispatcher and voice channel, dropped (never queued) during an incident,
  the cooldown, a break or outside a session. They open no incident and
  have no duration.
- **Phone messages** for Friendly, Strict and Ruthless (episodes,
  reminders and cumulative-usage lines) and a `phone` list in
  `custom_messages`. They use the system voice; the 228-line natural-voice
  catalog is unchanged.
- **Phone metrics** (analytics schema 2, migrated automatically; v1 still
  read without writing): Android-monitored time, phone distraction time and
  episodes, iPhone usage totals and reminders. Shown on their own line in
  the Focus Report and as new last columns in the CSV export.
- The paired phone's key in `user_files/profiles/<key>/companion.json`
  (0600, atomic, never through a link); never in the config, analytics or
  logs.
- Tests: a simulated phone over real TLS (`tests/companion_phone.py`), a
  fake link for Python 3.12, and new link, hub, protocol, integration and
  Qt tests.
- `tools/headless/run_companion.py`: the companion in an isolated, headless
  real Anki with a simulated phone (also in CI on macOS), and
  `tools/companion_phone_sim.py`, a simulated phone for manual testing
  (DEVELOPMENT.md rows 113–129). Both are development-only.

### Changed
- Distraction time while several detectors are active goes to the phone,
  then to switching away, then to inactivity (sessions without a phone are
  unchanged).
- The privacy test allows `socket`/`ssl` in `integration/companion_link.py`
  only, and checks it only listens locally.
- The install lifecycle driver builds the old v0.2.0 package without the
  vendored-file requirement (that version has no vendored code); the new
  package is checked in full.
- The settings window no longer reads the stored config every second for
  the companion status.
- `docs/PRIVACY.md`, `docs/ANALYTICS.md`, `docs/ARCHITECTURE.md`,
  `docs/MOBILE.md`, `docs/ROADMAP.md`, `anki_bully/config.md` and the
  settings window's Privacy tab describe the companion, the key file's
  limits, and the iPhone limitation (monitoring may continue until a
  phone-side schedule ends; a proposal, not approved for release).

### Fixed (manual acceptance testing)
- A phone episode open during a settings change that restarts tracking was
  counted as a new incident: a second first message, an extra escalation
  step, and a second phone episode in analytics. It now continues the same
  incident.
- Switching away from Anki and back ended the incident and dropped an open
  phone episode, so the rest of it counted as focus. Only the phone ends a
  phone episode now.
- The settings window kept showing "Phone unpaired." after a new pairing
  started.
- The simulated phone could show the confirmation code of an earlier
  attempt.

## Unreleased: Phase 6B.1, transport hardening and session safety (branch `feature/mobile-companion`)

Spikes only; the add-on is unchanged. Results: `docs/MOBILE-6B.md` §9.

### Added
- iPhone Screen Time spike: the DeviceActivity extension reports each
  cumulative-usage threshold over the full TLS-PSK protocol, with the device
  key in a shared Keychain access group (never in shared preferences).
  Sessions: with the desktop (accountability, or with blocking), a
  phone-only 15-minute block, Stop; probes for limits, re-arming and
  extension run time.
- Prototype: an iPhone `usage` event (cumulative seconds), handled as a
  point event (deduplicated per session and threshold, at most 64 per
  session, monitoring shown as `unconfirmed`, never as a heartbeat-backed
  `active`); `spike_server.py --credentials-file` so a pairing survives a
  desktop restart; 120 prototype tests (was 111).
- Windows CI for the listener (`.github/workflows/mobile-spike.yml`, feature
  branch only): the prototype tests and the listener inside isolated Anki
  25.7.5 and 26.9.4 on Windows runners, with an outside Python phone client
  (`mobile/spikes/desktop/python_client.py`, `run_listener_ci.py`).
- Draft Family Controls distribution entitlement request
  (`mobile/spikes/apple/ENTITLEMENT-REQUEST.md`); not submitted.
- Platform event model for 6C (`docs/MOBILE.md` §9.1).

### Changed
- Android spike: TLS-PSK through Bouncy Castle's documented
  `org.bouncycastle.tls` API (bctls 1.87) instead of the platform
  Conscrypt's undocumented duck-typed key manager. Interop 14/14, tamper and
  impersonation refused, service lifecycle 9/9 on the emulator.

### Measured
- iPhone: five thresholds (10/30/60/120/180 s) each fire once with ±3 s
  jitter; use before a session doesn't count; reports from the extension
  take 75–155 ms (TLS handshake 42–119 ms) at 2–3.4 MB of memory; a desktop
  restart makes the extension stop monitoring and clear shields itself;
  strict blocks survive a phone restart and lift at the scheduled end (3 s
  late) with the app closed; schedules under 15 min are refused; time on
  the shield screen counts as use.
- Windows runners (run 51534746894): prototype 120/120, listener 10/10 and
  client 12/12 on both Anki versions.

### Fixed (spike and tests)
- iPhone: iOS's late end for a replaced schedule cleared the new session's
  token (and would have lifted a new block); the extension now acts only on
  the schedule's planned end.
- iPhone: the extension reported "permission revoked" because authorization
  reads `notDetermined` inside extensions; it no longer reports revocation.
- Tests: a closed-port check timed out on Windows, which retries a refused
  connect for about 2 s; the timeout is longer and "refused" is still
  required.

## Unreleased: Phase 6B, mobile connectivity and platform spikes (branch `feature/mobile-companion`)

Device spikes only; the add-on is unchanged (nothing in `anki_bully/`,
`tests/`, `tools/` or packaging was touched). Results: `docs/MOBILE-6B.md`.

### Added

- `mobile/spikes/`: development-only native clients and drivers:
  - a Swift Network.framework TLS-PSK client (macOS CLI and an iOS app built
    and signed without an Xcode project) and a Screen Time app with a
    DeviceActivity extension (XcodeGen spec);
  - a Kotlin Android app: the same interop script, and usage-access
    monitoring in a `connectedDevice` foreground service, driven over adb;
  - an interop harness with a recording/tampering relay and a fake desktop;
  - the prototype listener inside a real, isolated, headless Anki.
- `mobile/prototype/spike_server.py`: the desktop side for those runs.

### Changed (prototype, following the approved 6B decisions)

- The listener exists only while pairing or studying; `study` frames carry a
  lease (45 s, renewed every 15 s) that phones obey.
- A confirmed screen-off is `dormant`, not unavailable.
- One phone per profile; 160-bit pairing secret with a derived offer id and
  a typed-code alternative to the QR code; local-network peers only.
- Every connection is a full TLS handshake (fresh server context): Apple's
  client resumed sessions, which hid which phone was connecting. Regression
  test added.
- A closed listener stops listening at once (`shutdown()` before `close()`):
  on Linux it kept accepting for up to a second and couldn't be reopened on
  the same port. Regression test added.
- Prototype tests: 63 → 111.

### Measured on a physical iPhone (with the user)

- Screen Time: signing works after the updated agreement; thresholds down
  to 10 s fire about 1–2 s late, also with the app closed; the monitor
  extension reaches the desktop once the app holds local-network
  permission; shielding, revocation and deletion behave correctly. The
  spike app gained a local-network check and a short-threshold session.

### Fixed (spike app)

- iPhone runs: the device runner missed the app's "DONE" line, and the
  interop harness started the study session after pairing, so a fast phone
  could reconnect while the listener was closed. Measured on an iPhone 17
  Pro afterwards: 14/14 in three runs.

- The Android spike kept a distraction that began offline open forever
  after a lease lapse; it now closes it with `cleared` once it can see the
  app has gone.

## Unreleased: Phase 6A, mobile companion research (branch `feature/mobile-companion`)

Research and an isolated prototype only. The add-on is unchanged; nothing in
`anki_bully/` was touched, and packages are identical.

### Added

- `docs/MOBILE.md`:
  - Android and iOS feasibility, with documented, measured and reported
    evidence kept apart
  - a transport comparison
  - QR pairing with TLS external PSKs
  - protocol v1
  - threat model and privacy contract
  - desktop integration plan and a proposed roadmap
- `mobile/prototype/`: a development-only, standard-library simulator of the
  link (desktop hub and server, simulated phone, scripted demo) with 63
  tests. It needs Python 3.13 and is never packaged.

## Unreleased (Phases 5.2B and 5.2C, natural voice; version still 0.3.0)

Not released. The recordings can't be distributed until Resemble AI confirms
redistribution rights, so packages built now contain none and behave exactly
like 0.3.0 except for the new setting.

### Added

- Phase 5.2C: offline recording-production tooling (`tools/voices/
  production.py`, `generate_library.py`, `expressive.json`, a review page):
  deterministic line IDs, plain and expressive takes, Whisper transcript
  checks, loudness, clipping and watermark checks, checksums, provenance,
  human approval bound to the exact audio, re-recording single lines, and
  resumable generation. Not run for the library: permission is pending.
- Phase 5.2C: `tools/repeat_tests.py` runs the suite repeatedly and keeps
  every run's full log.

- **Voice type** (Settings → Alerts): *System voice* (default, unchanged for
  existing users) or *Natural voice (AI-generated)*. The natural voice plays
  recordings bundled with the add-on, locally, through Qt Multimedia, once a
  voice is approved for distribution; none are included yet, so it uses the
  system voice (and Settings says so). Your
  own messages, unrecorded lines and escalation counts above 9 use the
  system voice. The setting says how many messages are recorded and why the
  system voice is used when it is.
- Test voice previews the natural voice with a recorded sample.
- Anki Bully's voice now stops as soon as card audio starts (recordings and
  system speech alike). Anki's own audio queue is never touched.
- New config key `voice_type` (`"system"` or `"natural"`).
- Packaging: a release gate that leaves voice recordings out unless the
  voice is approved in both the build script and the voice's index.
- `tools/headless/run_voice.py` (isolated real-Anki playback checks with
  synthetic tones) and `tools/voices/install_private_voice.py` (private
  development recordings, never packaged).

### Fixed

Phase 5.2C (reliability audit):

- A recording whose end Qt never reported was assumed finished at its
  deadline but not stopped, so the system voice could start over it (an
  unrecorded escalation part, or the next message). It's now stopped at the
  deadline.
- A system utterance whose end was never confirmed could still be talking
  when a recording started. It's now stopped first.
- A late deadline for an earlier clip (Anki retries a single-shot timer that
  fires while a progress window is open, and stopping the timer can't cancel
  the retry) could cut the next clip short and free the channel while it
  still played. Deadlines now carry their clip's number.
- When card audio started after a clip's deadline had passed but before its
  timer ran, the channel briefly started the message's next part before
  stopping. It now stops without advancing.
- The natural voice stayed on the audio output that was the default when it
  first played (Qt doesn't follow changes), so headphones connected later
  were ignored. Each clip now uses the current default output.
- Packaging: Python files anywhere in the add-on folder were packaged, so a
  virtual environment, model cache or generator placed inside it would have
  shipped. Only the add-on's own modules are packaged now, and `--check`
  rejects others. An approved voice now fails the build if its index is a
  symlink, lists stale or duplicate lines, or its folder holds unlisted files.
- The config help and this entry no longer suggest that natural-voice
  recordings ship today.

Phase 5.2B:

- Settings → Alerts: the indented Voice type row left its indent out of its
  minimum width, so with wide fonts (Windows CI at 1.6× text, or any
  platform at about 2.4×) the voice choice was squeezed by exactly the indent
  at the minimum window size. Rows now count their own margins.
- Large text no longer pushes the settings window or the Focus Report wider
  than the window (Windows CI at 2.4× and 2.8× text: the Alerts page was 886
  and 1026 px wide in a 680 px window). The cause was general: some controls
  were as wide as their whole text, and some rows never stacked. Now:
  - Combo boxes, push buttons and radio buttons wrap their text when
    narrow (`WrapComboBox`, `WrapPushButton`, `WrapRadioButton`, like the
    existing `WrapCheckBox`): only the longest word must fit. At ordinary
    sizes they're the native controls, unchanged.
  - The privacy points, the report's breakdown and learned-timing rows, and
    the volume and reminder rows stack when they don't fit side by side.
  - Headings, form labels and the report's values wrap.
- The window's own buttons (Save, Cancel, Restore Defaults; Export CSV,
  Settings, Close) stack vertically when they don't fit in a row, instead of
  being squeezed. The window also grows tall enough for wrapped warning
  banners.
- A scrolling page could stay sized for text that had since rewrapped, so
  its bottom was cut off out of reach of the scroll bar. Seen with large
  text in the report's tiles and on the Alerts tab after resizing.
- A possible crash when opening the settings window or the Focus Report:
  both searched their own children for push buttons (`findChildren`), and
  PyQt's search can return a stale wrapper of a widget Qt has already
  deleted, whose address now holds another object (Windows CI crashed in the
  layout tests' version of that search: an access violation on a
  `QBoxLayout` wrapped as a `QScrollBar`). The windows now keep the widgets
  they create and never search for them.
- Settings: the Fixed threshold, Grace period and Cooldown labels could be
  cut off at the right with large text (Windows CI at 2.8×): Qt's form
  layout never wraps a label. They're now ordinary rows whose label wraps,
  and whose field moves below the label when both don't fit.
- At ordinary text sizes nothing looks different. Offscreen and native macOS
  renders at 1.0× and 1.6× text are pixel-identical to before, except the
  three labelled fields, which sit where they did to within a pixel.

### Changed

- Automated checks now decode the shipping format (Ogg Opus, a synthetic
  tone) and open it with the add-on's player on every platform, including
  CI runners without an audio device.
- CI installs `libpulse0` on Linux, which Qt Multimedia needs, and prints
  the Qt and audio environment.
- The privacy statement now mentions bundled recordings played locally.
- Layout tests (`tests/test_responsive_qt.py`) cover every settings tab and
  every Focus Report state in every offscreen Qt style, at 1.0×–2.8× text
  and at the text widths Windows CI produced, at the minimum, default and a
  wide width, and while resizing back and forth. A failure prints the layout
  tree that made the page too wide (`qt_layout.explain_minimum_width`). The
  checks walk the windows' layouts rather than every child object Qt
  created, and hold no reference cycles.
- CI also runs on pushes to `fix/...` branches.

## 0.3.0: First public desktop beta (prepared 2026-12-20, not yet released)

Phase 5 (local focus analytics and remembered learned timings) plus the
release work for the first public beta. Requires Anki 25.07 or newer.

Upgrading from 0.2.0 keeps your settings and custom messages. Saved analytics
and learned timings carry over to later updates too.

**Verified:** the automated tests pass with real Qt on macOS, Windows and Linux,
against Anki 25.7.5 and 26.9.4 (CI run 50653129494, commit `03fc972`); this is
offscreen, automated checking. Checked by hand only on macOS. On Windows and
Linux, speech, OS notifications and native look and behavior haven't been
checked by a person yet.

### Added

- **Focus Report** (Tools → Anki Bully → Focus Report…), a native window
  with:
  - periods: Today, Last 7 days, Last 30 days and All time
  - estimated focus time and rate, detected distraction incidents,
    distractions per study hour, the longest estimated focus streak, review
    attempts and messages delivered
  - a daily (or weekly) trend chart, and distractions by detector
  - how soon you resumed after a message
  - learned-timing progress
  - comparisons with the previous period when both have enough data

  Every number is defined in the new
  [measurement contract](docs/ANALYTICS.md).
- **Focus analytics** (`analytics_enabled`, off by default): one aggregate
  record per review session, saved per profile in a versioned SQLite
  database in the add-on's `user_files` folder. It's saved about once a
  minute during a session, and sessions cut short are marked incomplete,
  never filled in.
- **Remembered learned timings** (`persist_adaptive_history`, off by
  default, independent of analytics): the adaptive history is restored when
  the profile opens. The algorithm and its parameters are unchanged.
- **Settings → Your data:** both switches, Open Focus Report, Export CSV…,
  Delete focus data…, Reset learned timings…, and where the data is stored.

### Changed

- The privacy summary, settings tooltips, `config.md` and
  [PRIVACY.md](docs/PRIVACY.md) describe the new opt-in stores. Nothing is
  written unless you turn them on.
- The automated privacy check now allows file access only in
  `core/storage.py`. Its network, camera, microphone, screen-capture and
  subprocess checks are unchanged.
- The settings window's layout helpers moved to `integration/layout.py`
  (no visible change).

### Fixed

- **"Export failed (StorageError)" with a valid file.** The window gave up
  waiting after 10 s and reported a failure while the export carried on and
  wrote the file. This can happen when the system makes the first write
  into a protected folder (such as Downloads) wait. A slow export, deletion
  or reset now says it's still running in the background, and its outcome
  is always written to the add-on log, which the message already pointed
  to. Real failures show their reason, for example "can't write the export
  (PermissionError)".
- **Export writes exactly the file you chose.** The save dialog adds
  `.csv` and asks before replacing a file. Previously the add-on could
  rename the path itself, which macOS doesn't allow in protected folders
  and which skipped the replace confirmation. A failed export no longer
  leaves a truncated file.
- **Status lines don't keep old results.** Each action replaces the
  previous message (a cancelled one clears it), and the Focus Report clears
  it when it reloads.
- **Opting out is immediate even with saves queued.** Saves queued before
  analytics are turned off, deleted or reset (or before remembered timings
  are turned off) are dropped. Turning Anki Bully off and analytics or
  remembered timings off in the same save no longer makes one last save.
- **Short durations show minutes and seconds** in the Focus Report:
  "2m 50s" instead of "2 min", "1h 05m" from an hour.
- **Windows and large text: controls cut off in narrow windows.** Long
  check-box labels and rows of controls had a fixed width, so with Windows'
  larger text or a large system font they were wider than the window and
  were cut off (pages never scroll sideways). Now long check-box labels wrap
  onto more lines, and rows of controls (personality choices, the message
  preview row, test buttons, the reminder row, the data buttons) stack
  vertically when they don't fit side by side. Form rows put a long label
  above its control, and the tab bar scrolls if its tabs don't fit. Both
  windows keep their compact minimum width instead of growing with the
  text. Nothing changes at the default size on macOS. The Focus Report's
  tiles reflow by the width actually visible; they could stay in four
  columns forever. Found by the Windows CI runs.
- **Rare crash opening the settings window (seen on Linux).** The settings
  window kept a reference to its Save button, and both windows kept their
  scroll areas. Qt creates and deletes some of these objects itself
  (standard buttons, scroll bars), and PyQt can't tell when they're
  deleted. After a window closed, a later window could get the old Python
  object for a new widget at the same memory address, and using it
  corrupted memory. Windows now keep no objects that Qt created, and drop
  every widget reference as soon as their dialog is destroyed. The crash
  was reproduced in a Linux container matching CI (about 1 run in 10 of the
  window tests); after the fix, 0 of 150.
- **A data folder that isn't a folder** is reported as unreadable on every
  platform. Windows used to report "nothing stored".
- **Updates and removal on Windows.** Anki moves `user_files` aside and
  deletes the add-on folder when updating or removing it, and Windows refuses
  while files are open. Before an update, Anki Bully now closes its database
  files and holds new saves until the update is done. When you remove it, it
  stops at once, saving first, and no longer recreates its data folder
  afterwards (this last part applied to every platform).
- **Reading never writes.** Opening the Focus Report or the Your data tab
  reads the database in read-only mode. A damaged file is reported and left
  exactly as it is; it's only set aside when a new session is recorded.
  Previously, merely reading could set it aside and create a new, empty
  database, even with analytics off.
- **An opt-out during a save in progress.** The check runs inside the save's
  transaction, so a save already under way when you turn analytics off or
  delete the data is rolled back.
- **A failed export no longer destroys the file it was replacing.** The CSV
  is prepared in full before the file is touched. If writing fails (a full
  disk, for example), the previous contents are put back.
- **OS notifications on Linux** escape their text, so a custom message
  containing markup isn't interpreted by the desktop's notification server.
- **Plain text** for every settings or report label that shows a file name, a
  folder or a hand-edited configuration value.

### Development

- `tools/headless/run_phase5.py`: isolated real-Anki run of a review with
  analytics, the Focus Report, export, restore and deletion.
- `tools/package_addon.py` builds the `.ankiaddon` from an allowlist, so
  `meta.json` and local data (databases, side files, corrupt copies, the
  salt) can never be packaged, even from a symlinked development install.
  The headless drivers copy the add-on the same way. Git ignores SQLite
  files, salts and exported reports anywhere in the checkout.
- Tests use a temporary add-ons folder and fail if the repository's
  `user_files` changes.

### Release engineering

- CI runs the real-Qt tests on Linux, macOS and Windows against Anki 25.7.5
  (Qt 6.9) and 26.9.4 (Qt 6.11), builds and validates the package, and runs
  an isolated headless install → upgrade → reinstall → disable → re-enable →
  removal test.
- `tools/package_addon.py`:
  - checks that the versions agree, the manifest is valid and every module
    compiles
  - builds byte-identical packages from the same source
  - writes a SHA-256 checksum
  - validates any package with `--check`
- `.gitattributes` keeps LF line endings on every platform.
- New: [CONTRIBUTING.md](CONTRIBUTING.md), [SECURITY.md](SECURITY.md), issue
  templates, [docs/RELEASE.md](docs/RELEASE.md) and launch drafts in
  `docs/launch/`.

## 0.2.0: Desktop MVP (prepared 2026-12-04, not yet released)

The first complete desktop version: Phases 0–4.1 of the
[roadmap](docs/ROADMAP.md). Requires Anki 25.07 or newer.

### Added

- **Settings window** (Phase 4): **Tools → Anki Bully → Settings…**, and the
  **Config** button in Tools → Add-ons (Shift+Config still opens Anki's JSON
  editor).
  - Personality, Detection, Alerts and Privacy tabs, plus a master on/off
    switch.
  - Examples from the real message library, and an editor for your own
    messages.
  - **Test voice** and **Test notification**, which never affect a review.
  - Save, Cancel and Restore Defaults, with the same validation as the
    config file. Unknown keys are kept, and changes made elsewhere while the
    window is open are detected.
  - Settings that don't affect tracking apply without restarting the review
    session.
- **Tools → Anki Bully menu**: settings, an Enabled toggle, break status,
  1/5/10-minute breaks and "End break now".
- **Interventions** (Phase 3):
  - Personalities: Friendly (default), Strict, Ruthless (opt-in, profanity)
    and Custom.
  - In-app notices that never take keyboard focus.
  - Optional OS notifications (experimental) and optional local
    text-to-speech.
  - A global cooldown and optional escalation.
- **Reliability** (Phase 3.1):
  - A distraction that starts during the cooldown is reconsidered when the
    cooldown ends.
  - Optional persistent reminders.
  - Returning to Anki ends a focus-loss incident.
  - Spoken messages never overlap.
  - The cooldown and escalation survive a config change.
- **Break mode**: suspends detection, and break time never affects adaptive
  learning.
- **Detection** (Phases 1–2): review-session tracking; inactivity against
  thresholds learned separately for questions and answers; detection of
  switching away from Anki. Anki's own dialogs, card audio and a busy Anki
  don't count as distractions.

### Changed

- Settings window layout (Phase 4.1):
  - Compact section headings instead of group boxes.
  - Short descriptions, with details in tooltips (also read by screen
    readers).
  - A default size that fits the screen.
  - A "More below ↓" button when a tab is cut off.
  - A 2×2 personality grid and custom-message counts.
  - Delivery and Timing sections on the Alerts tab.
  - A two-column Privacy tab.
- Settings window tabs use the platform's native tab style again, so the
  selected tab is clearly visible on macOS.
- Extra space between the "Enable Anki Bully" switch and the tabs.

### Fixed

- Speech whose end the engine never confirmed is stopped before the next
  message, so speech can't overlap.

### Development

- Headless real-Anki test runs (`tools/headless/`) are isolated from a
  running Anki and from your data folder.
- Qt settings-window tests run against `aqt` 25.7.5 and 26.9.4.

### Privacy

Unchanged: everything runs locally, with no network access, camera,
microphone, screen capture or tracking of other apps. Card content is never
read, and message text is never logged. See [docs/PRIVACY.md](docs/PRIVACY.md).

## 0.1.0 (unreleased)

Development version covering Phases 0–3.1. Never packaged or published.
