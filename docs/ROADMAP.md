# Roadmap

Phases are delivered in order. Each one ships tested, documented and within
the [privacy guarantees](PRIVACY.md). Scope beyond Phase 0 is a proposal and
may change.

## Phase 0: Project foundation ✅ (current)

- Repository layout, add-on entry point, default config, manifest
- Core/integration boundary, enforced by tests
- pytest, Ruff, strict mypy, GitHub Actions CI (Python 3.12 + 3.13, real-`aqt` type check)
- Documentation: architecture, privacy, development, this roadmap

## Phase 1: Review session tracking and basic inactivity

- Track review session state from reviewer hooks (`reviewer_did_show_question`,
  `reviewer_did_answer_card`, `state_did_change`)
- Fixed, configurable inactivity threshold
- A single, simple in-app nudge (tooltip or dialog)

## Phase 2: Adaptive inactivity detection

- Derive per-user, and possibly per-deck, expected answer times from Anki's
  review log timings (read-only, aggregated)
- Flag inactivity relative to your own history instead of a fixed number

## Phase 3: Desktop focus and distraction detection

- Detect when Anki loses focus mid-review (Qt application state only, no
  OS-wide monitoring)
- Grace periods and "I'm on a break" handling

## Phase 4: Humorous interventions

- Customizable message packs and escalation levels
- Optional voice lines via the OS's local text-to-speech, no cloud TTS

## Phase 5: Local analytics

- Local focus/distraction statistics view
- Export and delete controls

## Phase 6: Mobile companion apps

- Versioned, documented local event protocol
- Explicit pairing and local-network transport
- Android and iOS apps that send minimal distraction events
