# Changelog

All notable changes to Anki Bully. Versions follow
[semantic versioning](https://semver.org/); the version is kept in sync across
`pyproject.toml`, `anki_bully/__init__.py` and `anki_bully/manifest.json`.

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
