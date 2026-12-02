# Roadmap

Phases are delivered in order. Each one ships tested, documented and within
the [privacy guarantees](PRIVACY.md). Scope beyond Phase 0 is a proposal and
may change.

## Phase 0: Project foundation ✅

- Repository layout, add-on entry point, default config, manifest
- Core/integration boundary, enforced by tests
- pytest, Ruff, strict mypy, GitHub Actions CI (Python 3.12 + 3.13, real-`aqt` type check)
- Documentation: architecture, privacy, development, this roadmap

## Phase 1: Review session tracking and basic inactivity ✅ (current)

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

## Phase 2: Adaptive inactivity detection

- Derive per-user, and possibly per-deck, expected answer times from Anki's
  review log timings (read-only, aggregated)
- Flag inactivity relative to your own history instead of a fixed number

## Phase 3: Desktop focus and distraction detection

- Detect when Anki loses focus mid-review (Qt application state only, no
  OS-wide monitoring)
- Grace periods and "I'm on a break" handling

## Phase 4: Humorous interventions

- First user-facing nudge when inactivity is detected (in-app, no OS notifications required)
- Customizable message packs and escalation levels
- Optional voice lines via the OS's local text-to-speech, no cloud TTS

## Phase 5: Local analytics

- Local focus/distraction statistics view
- Export and delete controls

## Phase 6: Mobile companion apps

- Versioned, documented local event protocol
- Explicit pairing and local-network transport
- Android and iOS apps that send minimal distraction events
