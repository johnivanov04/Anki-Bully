# Anki Bully

An open-source, privacy-first [Anki](https://apps.ankiweb.net/) add-on that keeps
you focused during flashcard reviews through humorous accountability: it
notices when you drift off mid-session and (lovingly) calls you out.

> **Status: v0.2.0, desktop MVP (Phases 0–4.1 of the [roadmap](docs/ROADMAP.md);
> not yet published on AnkiWeb).** Set everything up in
> **Tools → Anki Bully → Settings…**, with no JSON editing needed. See the
> [changelog](CHANGELOG.md).
>
> During reviews the add-on detects two things:
> - **inactivity**, against thresholds learned from your own question and
>   answer times (robust median/MAD statistics)
> - **switching away from Anki** to another app, after a 5 s grace period
>
> Anki's own dialogs, card audio and progress dialogs don't count. Each
> distraction gets a message, at most one every 30 s. One that starts during
> that cooldown is delivered when it ends, if you're still distracted.
> Optional reminders repeat while you stay distracted. Messages come in the
> personality you choose, previewed in the settings: **Friendly** (default),
> **Strict**, **Ruthless** (opt-in, profanity) or your own **custom** lines.
> They appear as a small notice over Anki that never takes keyboard focus.
> Spoken messages (offline text-to-speech) and OS notifications are
> optional. The same menu starts a 1-, 5- or 10-minute break.
>
> **In development (Phase 5, unreleased):** an opt-in **Focus Report**
> (Tools → Anki Bully → Focus Report…) with your estimated focus, detected
> distractions, review attempts and trends for today, 7 days, 30 days or all
> time. Also opt-in: remembering learned timings across restarts. Both are
> off by default, stay on this computer, and can be exported or deleted
> (Settings → Your data). The numbers are estimates, defined in
> [docs/ANALYTICS.md](docs/ANALYTICS.md). This is implemented and tested,
> but not yet verified by hand, so the version stays 0.2.0.

## Privacy in one paragraph

Anki Bully runs locally. It never uses your webcam, microphone or screen
contents, never records keystrokes or which other apps or sites you use, never
reads card content, and needs no account or cloud service. Focus detection
only asks Qt whether Anki itself is the active application. Learned timings
stay in memory unless you choose to remember them. Focus analytics are off
unless you turn them on. Both are stored only in the add-on's own folder on
this computer, never synced, and deletable. Speech is synthesized locally by
your operating system. Your custom messages are never logged. Full details:
[docs/PRIVACY.md](docs/PRIVACY.md).

## Platform support

| | Status |
|---|---|
| Anki | 25.07 or newer (`min_point_version` 250700). |
| macOS | **Verified** by hand on Anki 26.9.4: distraction detection, in-app notices, OS notifications, speech (also with another app in front), the Ruthless personality, and the settings window (every tab fits at the default size). Other checks in the [manual checklist](docs/DEVELOPMENT.md#manual-verification) are covered by automated tests, not yet by hand. |
| Windows, Linux | **Not verified.** The code uses only cross-platform Qt and Anki APIs, but notifications, speech and the settings layout haven't been tried there. |
| Phase 5 (unreleased) | Automated and headless-tested on macOS against Anki 26.9.4 and 25.7.5 (real SQLite, real Qt offscreen, isolated real-Anki runs). **Not yet verified by hand**, on any platform. |
| Automated tests | Unit tests on Python 3.12 and 3.13. Type checks and Qt tests (settings window and Focus Report, offscreen) against `aqt` **25.7.5** and **26.9.4**. Isolated headless runs in a real Anki 26.9.4 (macOS build) and `aqt` 25.7.5. CI runs the same suite on Linux. |
| Qt | PyQt6 via `aqt.qt`, plus `PyQt6.QtTextToSpeech` (bundled with Anki) for optional speech. |
| Python | Anki bundles 3.13; local development uses 3.12. |

### Known limitations

- **OS notifications are experimental.** Each message is a separate
  Notification Center entry, and an icon appears in the menu bar while
  they're on.
- **Learned timings start over** whenever Anki restarts or you switch
  profiles, unless you turn on remembering them (Phase 5).
- **Focus analytics are estimates.** "Focus" means no distraction was
  detected, not measured attention; inactivity can be a hard card. Sessions
  over midnight count for the day they started.
- **Detection checks once a second**, and a focus loss is reported after its
  grace period (5 s by default).
- **Leaving Anki minimized but still active** (without clicking another app)
  isn't a focus loss; inactivity detection still applies.
- **Any Anki window in front** (Browse, Edit, …) pauses detection, however long
  it stays open.
- **Anki's own short notices** (for example "Card buried") replace an
  in-app notice from Anki Bully, and the other way round.
- **Adaptive parameters are provisional:** they're engineering defaults, not
  yet calibrated against real usage.

Full lists: [Known limitations](docs/ARCHITECTURE.md#known-limitations-phase-2)
in the architecture notes.

## Quick start (development)

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip      # pip >= 25.1 is needed for --group
python -m pip install --group dev

ruff check . && ruff format --check . && mypy && pytest
```

To load the add-on into Anki on macOS, symlink the `anki_bully/` folder into
Anki's add-ons folder. Step-by-step instructions are in
[docs/DEVELOPMENT.md](docs/DEVELOPMENT.md#loading-the-add-on-into-anki-macos).

## Repository layout

```
CHANGELOG.md           Release notes
anki_bully/            The add-on itself (this folder is what Anki loads)
  __init__.py          Entry point; does nothing unless running inside Anki
  core/                Pure Python logic; must never import aqt/anki/Qt
    config.py          Typed, validated configuration
    session.py         Session tracker: phases, timing, pauses, detection
    adaptive.py        Robust median/MAD thresholds + rolling history
    focus.py           Focus-loss detector with grace period
    distraction.py     Unified distraction events + incident grouping
    interventions.py   Intervention decisions: dedup, cooldown, escalation, delivery plan
    messages.py        Personalities, message library, shuffle bags
    breaks.py          Break timer
    settings.py        Settings model: draft, validation, previews, privacy text
    analytics.py       Focus analytics: per-session records (measurement contract)
    report.py          Focus Report aggregation: periods, rates, trends, comparisons
    storage.py         SQLite storage in user_files (the only module touching files)
    common.py          Shared Clock / ReviewPhase types
  integration/         Thin Anki/Qt glue; the only place that talks to Anki
    addon.py           Setup/teardown, hook registration, live config reload
    session_controller.py  Hook/signal callbacks, poll timer, breaks, logging
    interventions.py   Executes intervention decisions (Qt-free, non-fatal)
    delivery.py        Qt channels: Anki tooltip, tray notifications, text-to-speech
    menu.py            Tools → Anki Bully menu (settings, report, on/off, breaks)
    settings_dialog.py Native Qt settings window
    previews.py        Test voice / test notification (isolated from reviews)
    analytics.py       Per-profile local data and its storage worker thread
    report_window.py   Native Qt Focus Report
    data_actions.py    Export / delete / reset with confirmations
    layout.py          Layout helpers shared by both windows
  config.json          Default configuration (shown in Anki's config editor)
  config.md            Help text for the config editor
  manifest.json        Metadata for installs outside AnkiWeb
  user_files/          Opt-in local data per profile (kept across updates, never synced)
tests/                 pytest suite (fake clock/timers/aqt); runs without Anki
tools/headless/        Isolated real-Anki test drivers (never touch your Anki)
docs/                  Architecture, privacy, roadmap, development guide
mobile/                Placeholder for future companion apps
.github/workflows/     CI: Ruff, mypy, pytest on Python 3.12 and 3.13
```

## Documentation

- [Architecture](docs/ARCHITECTURE.md): module boundaries and design decisions
- [Privacy](docs/PRIVACY.md): what we will and will never collect
- [Analytics](docs/ANALYTICS.md): what every Focus Report number means
- [Roadmap](docs/ROADMAP.md): planned phases
- [Changelog](CHANGELOG.md): what changed in each version
- [Development](docs/DEVELOPMENT.md): setup, checks, loading into Anki, packaging

## License

[MIT](LICENSE)
