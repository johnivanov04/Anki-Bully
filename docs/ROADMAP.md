# Roadmap

Ten phases, delivered in order. Each one ships tested, documented and within
the [privacy guarantees](PRIVACY.md). Scope beyond the current phase is a
proposal and may change.

**v0.2.0 (desktop MVP)** contains Phases 0–4.1; see the
[changelog](../CHANGELOG.md). It hasn't been published yet: AnkiWeb
packaging and a verified Windows/Linux matrix are part of Phase 9.

**Phase 5 and 5.1 are done** and checked by hand on macOS. **v0.3.0, the
first public desktop beta, is ready to publish** (version set, not yet
tagged or uploaded). It contains Phase 5 and the release-engineering part of
Phase 9:
- cross-platform CI
- reproducible packaging
- an install/upgrade test
- release and launch documentation

The readiness assessment is in [RELEASE-READINESS.md](RELEASE-READINESS.md).
Windows and Linux are covered by automated tests only; checking them by hand
is still open.

| Phase | Scope | Status |
|---|---|---|
| 0 | Project foundation | ✅ |
| 1 | Review session tracking and basic inactivity | ✅ |
| 2 | Adaptive distraction detection | ✅ |
| 3 | Intervention engine (3.1: reliability) | ✅ |
| 4 | Settings interface (4.1: layout polish) | ✅ v0.2.0 |
| 5 | Local focus analytics and remembered timings (5.1: finalization) | ✅ v0.3.0 |
| 6 | Mobile communication | 6A–6B.1 research and spikes done; 6C desktop integration done on the mobile branch (macOS checked by hand) |
| 7 | iPhone companion app (7.1: physical-device reliability) | ✅ on the mobile branch; 7.1 partly checked by hand (rest not performed) |
| 8 | TestFlight and App Store preparation | 8A–8B prepared (Card Bully 0.4.0 + add-on 0.4.0b1); waiting on Apple's entitlement and an independent device check |
| 9 | Public release | in progress (v0.3.0 desktop beta ready to publish) |

**Roadmap change (December 2026):** the iPhone comes first. Android is
deferred indefinitely and isn't needed for the first release; the desktop
keeps its Android support from 6C (off by default, no Android app exists).

## Phase 0: Project foundation ✅

- Repository layout, add-on entry point, default config, manifest
- Core/integration boundary, enforced by tests
- pytest, Ruff, strict mypy, GitHub Actions CI (Python 3.12 + 3.13, real-`aqt` type check)
- Documentation: architecture, privacy, development, this roadmap

## Phase 1: Review session tracking and basic inactivity ✅

- Pure-Python session tracker in `core/session.py`: session start/end,
  question, answer reveal, grade, review count, session duration, per-card
  timing
- Integration with official reviewer and lifecycle hooks (`state_did_change`,
  `reviewer_did_show_question`, `reviewer_did_show_answer`,
  `reviewer_did_answer_card`, `reviewer_will_end`, `profile_will_close`)
- Inactivity detection with a configurable threshold (default 60 s), reported
  once per idle period and checked by a 1 s non-blocking Qt timer
- Content-free diagnostic logging. Session data is kept in memory only.
- Live config reload. Safe under repeated initialization.
- No user-facing interventions yet. Inactivity was only logged; nudges came
  in Phase 3.

## Phase 2: Adaptive distraction detection ✅

This phase merged the former "adaptive inactivity" and "desktop focus
detection" phases.

- Separate question and answer thresholds, learned from live review timings
  with robust statistics: median + 3 × 1.4826 × MAD over the last 100
  eligible observations, clamped to 25–180 s. The fixed threshold is used
  until 20 observations exist, and the threshold is locked per phase.
  Parameters are provisional.
- Contaminated observations are excluded: focus loss, Anki dialogs, busy
  Anki, abandoned phases. Inactivity-only phases are recorded with a cap, so
  slower study can still be learned.
- The history is kept in memory per profile and cleared on profile close.
- Application focus-loss detection: Qt application state only, with a 5 s
  grace period, one signal per absence. Anki's own dialogs don't count.
- Unified `DistractionEvent` model. Overlapping detectors are grouped into
  one incident, and listeners are the hook point for interventions.
- Legitimate interruptions handled: Anki dialogs, audio playback, progress
  dialogs and a busy UI thread.

## Phase 3: Intervention engine ✅

- Pure-Python engine that reacts only to *new* distraction incidents, with a
  global 30 s cooldown (suppressed, never queued) and optional per-session
  escalation
- Personalities: Friendly (default), Strict, Ruthless (opt-in, profanity),
  plus custom messages. At least 15 context-accurate messages per
  personality per distraction type, chosen with shuffle bags
- In-app notices through Anki's tooltip (never takes focus). In the
  background: an experimental OS notification, or the notice waits until
  Anki is active again
- Optional voice through Qt's local text-to-speech (off by default, never
  overlapping, cancelled on session end, break or shutdown)
- Break mode (1/5/10 minutes or until resumed) from **Tools → Anki Bully**,
  which suspends detection and excludes break time from adaptive learning
- Validated, backwards-compatible config; failures in any delivery channel
  are non-fatal

### Phase 3.1: Intervention reliability ✅

- Level-triggered engine: a distraction that starts during the cooldown is
  reconsidered when the cooldown ends, against the *current* state (never a
  queued, stale message)
- Optional persistent reminders while a distraction continues
  (`persistent_reminders`, `reminder_interval_seconds`)
- Returning to Anki resolves a focus-loss incident, so leaving again is a
  new incident without grading a card
- Speech busy-guard: Qt's completion signal, with a conservative length
  estimate where the engine doesn't report state
- Cooldown and session escalation survive saving the config

## Phase 4: Settings interface ✅

- Native Qt settings window (Tools → Anki Bully → Settings…, and Add-ons →
  Config; Shift+Config keeps Anki's JSON editor) with Personality,
  Detection, Alerts and Privacy tabs and a master switch
- Personality descriptions, live examples from the real message library,
  custom message editor for the `any`/`inactivity`/`focus_loss` categories
- Test voice / test notification previews that can't affect review state
- Save / Cancel / Restore Defaults, validation with the same rules as the
  parser, unknown keys kept, conflict handling for changes made elsewhere
- Settings applied in place when tracking isn't affected (no session restart)
- Tools menu: settings, on/off, break status, 1/5/10-minute breaks, end break
- Reliability: speech with an unconfirmed end is stopped before the next
  message; headless Anki test runs are isolated from your own Anki

### Phase 4.1: Settings layout polish ✅

- Compact section headings, short descriptions with details in tooltips
  (also read by screen readers)
- A default size that fits the screen, and a "More below ↓" button when a
  tab is cut off
- Reorganized Personality, Alerts and Privacy tabs
- Native tab style, so the selected tab is clearly visible on macOS

## Phase 5: Local focus analytics and remembered timings ✅ (pending manual verification)

- A measurement contract first ([ANALYTICS.md](ANALYTICS.md)): five time
  categories that always add up, distraction counted from detection,
  incidents vs episodes vs messages, config restarts not inflating counts,
  monotonic durations with local-date attribution
- Opt-in focus analytics (off by default): one aggregate record per review
  session in a versioned SQLite database per profile, checkpointed every
  minute, with incomplete sessions marked rather than filled in
- Opt-in remembered learned timings (off by default, independent of
  analytics): the existing adaptive history restored when the profile opens,
  with the same algorithm and parameters
- **Focus Report** (Tools → Anki Bully): Today, Last 7 days, Last 30 days and
  All time, with summary tiles, a trend chart, distractions by detector,
  responses after a message, learned-timing progress, and comparisons when
  there's enough data
- Intervention response timing: one sample per distraction, return to Anki
  vs resuming review, no causal claims
- Settings → Your data: both switches, export CSV, delete focus data, reset
  learned timings, and where it's stored
- Storage that survives corruption, locks, read-only disks and newer
  versions without ever interrupting a review

Deferred from the earlier plan:
- Seeding the cold start from Anki's review log (it would read the
  collection)
- Calibrating the adaptive parameters (needs real usage data first)

### Phase 5.2B: Natural voice playback (in progress; distribution blocked)

- Recorded natural voice (Chatterbox Turbo default voice, AI-generated,
  made in advance) played locally with Qt Multimedia; system speech for
  custom messages, unrecorded lines and escalation counts above 9 ✅
- Deterministic message-to-recording keys; stale recordings never play ✅
- Voice type choice, preview and AI disclosure in Settings → Alerts ✅
- Card audio always wins; one voice channel, no overlap ✅
- Release gate: recordings are packaged only once the voice is approved ✅
- **Blocked:** redistribution permission from Resemble AI (pending), then
  the full recording library and manual checks on Windows and Linux. See
  [VOICE.md](VOICE.md).

## Phase 6: Mobile communication

**6A: feasibility, architecture and isolated prototype ✅** (branch
`feature/mobile-companion`; nothing in the add-on). See
[MOBILE.md](MOBILE.md):
- **Android:** feasible, best-effort (usage access plus a user-started
  foreground service).
- **iPhone:** reliable real-time detection isn't possible with public APIs;
  only Screen Time threshold events, behind an Apple-approved entitlement.
- **Transport:** local Wi-Fi with TLS and a pre-shared key from a QR code,
  measured working in Anki's own Python.
- **Prototype:** the desktop hub and server plus a simulated phone, with
  63 tests.

**6B: connectivity and platform spikes ✅** (throwaway code in
`mobile/spikes/`). See [MOBILE-6B.md](MOBILE-6B.md):
- **Interop measured:** Apple Network.framework and Android's platform TLS
  both complete the protocol (TLS 1.2 ECDHE-PSK, forward secret).
- **Android detection measured on an emulator;** physical phones not yet.
- **iPhone (6B.1, physical device):** the connection passes all checks;
  Screen Time usage thresholds arrive 1–2 s late and reach the desktop over
  TLS from the extension even with the app closed; app blocking lifts on
  schedule, on revocation and on deletion. A suspended iPhone can't
  reliably receive "stop", so iPhone monitoring must be a bounded schedule
  started on the phone.
- **Android TLS:** the documented Bouncy Castle client replaces the
  undocumented platform route. Windows listener CI passes.

**6C: desktop integration ✅** on `feature/mobile-companion`, off
by default. See [MOBILE.md](MOBILE.md) §15:
- TLS listener that runs only while pairing or studying; QR and typed-code
  pairing with a confirmation code; one phone per profile; Unpair.
- Android phone use as a third detector (`PHONE` episodes in the existing
  incident model); iPhone usage totals as one-off reminders sharing the
  cooldown and voice channel.
- Separate phone metrics (analytics schema 2), phone messages for each
  personality, and a *Phone companion* section in Settings.

Manual acceptance on macOS passed (MOBILE.md §15.1); Windows and Linux are
still to be checked by hand.

Original scope:
- Versioned, documented local event protocol (parsed in `core/`)
- Explicit pairing and local-network transport in the desktop add-on; no
  cloud relay
- A new `DistractionKind` for companion signals, flowing through the
  existing incident and intervention pipeline

## Phase 7: iPhone companion app (built, in review)

Native SwiftUI app plus a DeviceActivity monitor extension in `mobile/ios/`,
on `feature/mobile-companion`. See [MOBILE.md](MOBILE.md) §16 and
[mobile/ios/README.md](../mobile/ios/README.md).
- Pairing by QR code or typed code with the existing protocol v1 (TLS 1.2
  ECDHE-PSK); the key lives in the Keychain on this device only.
- **Accountability:** started on the iPhone for 15, 30, 60 or 120 minutes
  while Anki reviews; Anki hears when the chosen apps reach 10 s, 30 s, 1, 2
  and 3 minutes of use in total. Point events only: no durations, no
  "stopped" signal, nothing queued.
- **Strict focus (optional):** blocks the chosen apps on the phone for a
  chosen time; Stop lifts it at once. The desktop can't start, extend or
  lift it. **Compiled out of the 0.4.0 beta** (Phase 8B): its clean-up
  wasn't verified on a device; clearing a leftover block stays.
- Tested with unit tests on the Simulator and against the production
  desktop code.

### Phase 7.1: Physical-device reliability (partly done)

The checklist in [mobile/ios/README.md](../mobile/ios/README.md): pairing,
threshold delivery with the app closed, breaks, session changes, Stop,
schedule expiry, block clean-up after restarts, revocation and deletion,
over sessions of 30–120 minutes. Done on the owner's iPhone: pairing,
authorization, the app picker and unpairing; the rest is "not performed"
(results in the iOS README).

## Phase 8: TestFlight and App Store preparation

- **8A (prepared):** entitlement request, App Store text and compliance
  answers, privacy policy and support pages (`site/`), reproducible archive,
  accessibility audit, TestFlight plan with a verification gate.
- **8B (prepared):** public name **Card Bully**, icon, strict focus off for the
  beta, `ITSAppUsesNonExemptEncryption = NO`, add-on 0.4.0b1 for testers.
- Waiting on: Family Controls (Distribution) for the app and its extension
  (Apple review), the App Store Connect record, publishing `site/`, and an
  independent physical-device check of reminders before external testers
  ([TESTFLIGHT.md](../mobile/ios/release/TESTFLIGHT.md) §4).

Android: deferred indefinitely (the 6B spikes and the desktop's Android
support remain for a later decision).

## Phase 9: Public release (in progress: v0.3.0 beta prepared; publication postponed for the natural voice)

- `.ankiaddon` packaging automation ✅ (reproducible, validated, checksums)
- Release process, versioning and user documentation ✅ ([RELEASE.md](RELEASE.md),
  CONTRIBUTING, SECURITY, issue templates, launch drafts)
- Automated platform matrix ✅ (CI on Linux, macOS and Windows × Anki 25.7.5 and 26.9.4; all green on run 50653129494)
- Verified-by-hand platform matrix for notifications and speech: macOS done;
  Windows and Linux pending
- AnkiWeb listing: drafted (`docs/launch/`), not published
- Support policy beyond the beta
