# Anki Bully

An open-source, privacy-first [Anki](https://apps.ankiweb.net/) add-on that keeps
you focused during flashcard reviews through humorous accountability: it
notices when you drift off mid-session and (lovingly) calls you out.

> **Status: Phase 3.1 (intervention reliability).** During reviews the add-on
> detects two things:
> - **inactivity**, against thresholds learned from your own question and
>   answer times (robust median/MAD statistics)
> - **switching away from Anki** to another app, after a 5 s grace period
>
> Anki's own dialogs, card audio and progress dialogs don't count. Each
> distraction gets a message (at most one every 30 s; one that starts during
> that cooldown is delivered when it ends, if you're still distracted), with
> optional repeating reminders, in the personality you choose: **Friendly** (default), **Strict**, **Ruthless** (opt-in,
> profanity) or your own **custom** lines. Messages appear as a small notice
> over Anki that never takes keyboard focus. Spoken messages (offline
> text-to-speech) and OS notifications are optional. **Tools → Anki Bully**
> starts a 1-, 5- or 10-minute break. See the [roadmap](docs/ROADMAP.md).

## Privacy in one paragraph

Anki Bully runs locally. It never uses your webcam, microphone or screen
contents, never records keystrokes or which other apps or sites you use, never
reads card content, and needs no account or cloud service. Focus detection
only asks Qt whether Anki itself is the active application. Learned timing
statistics stay in memory, and speech is synthesized locally by your
operating system. Your custom messages are never logged. Full details:
[docs/PRIVACY.md](docs/PRIVACY.md).

## Compatibility

| | |
|---|---|
| Anki | 25.07 or newer (`min_point_version` 250700). Type-checked against `aqt` **25.7.5** and **26.9.4**; tested end-to-end (headless) on the installed **26.9.4** macOS build and on `aqt` 25.7.5. |
| Qt | PyQt6 via `aqt.qt` (plus `PyQt6.QtTextToSpeech`, bundled with Anki, for optional speech) |
| Notifications | In-app notices: all platforms (Anki's own tooltip). OS notifications: **verified on macOS** (manual testing, Anki 26.9.4); Windows and Linux not verified. |
| Speech | Qt text-to-speech with the platform's local engine. **Verified on macOS** (manual testing, including while another app is in front); Windows and Linux not verified. |
| Python | Anki bundles 3.13; local development uses 3.12 |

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
    common.py          Shared Clock / ReviewPhase types
  integration/         Thin Anki/Qt glue; the only place that talks to Anki
    addon.py           Setup/teardown, hook registration, live config reload
    session_controller.py  Hook/signal callbacks, poll timer, breaks, logging
    interventions.py   Executes intervention decisions (Qt-free, non-fatal)
    delivery.py        Qt channels: Anki tooltip, tray notifications, text-to-speech
    menu.py            Tools → Anki Bully break menu
  config.json          Default configuration (shown in Anki's config editor)
  config.md            Help text for the config editor
  manifest.json        Metadata for installs outside AnkiWeb
  user_files/          Preserved by Anki across updates (unused for now)
tests/                 pytest suite (fake clock/timers/aqt); runs without Anki
docs/                  Architecture, privacy, roadmap, development guide
mobile/                Placeholder for future companion apps
.github/workflows/     CI: Ruff, mypy, pytest on Python 3.12 and 3.13
```

## Documentation

- [Architecture](docs/ARCHITECTURE.md): module boundaries and design decisions
- [Privacy](docs/PRIVACY.md): what we will and will never collect
- [Roadmap](docs/ROADMAP.md): planned phases
- [Development](docs/DEVELOPMENT.md): setup, checks, loading into Anki, packaging

## License

[MIT](LICENSE)
