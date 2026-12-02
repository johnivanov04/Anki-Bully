# Roadmap

Phases are delivered in order. Each one ships tested, documented and within
the [privacy guarantees](PRIVACY.md). Scope beyond the current phase is a
proposal and may change.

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
- No user-facing interventions yet. Inactivity is only logged, and nudges move
  to Phase 4.

## Phase 2: Adaptive distraction detection ✅ (current)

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

## Phase 3: Humorous interventions

- First user-facing nudge on a *new* distraction incident (in-app, no OS
  notifications required)
- "I'm on a break" mode that suspends detection
- Customizable message packs and escalation levels
- Optional voice lines via the OS's local text-to-speech, no cloud TTS

## Phase 4: Local analytics

- Optional persistence of the adaptive history and distraction counts in
  `user_files/`, with export and delete controls
- Possibly seed the cold start from Anki's own review-log answer times
  (read-only, aggregated)
- Local focus/distraction statistics view
- Calibrating the provisional adaptive parameters against real usage

## Phase 5: Mobile companion apps

- Versioned, documented local event protocol
- Explicit pairing and local-network transport
- Android and iOS apps that send minimal distraction events
