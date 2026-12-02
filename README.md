# Anki Bully

An open-source, privacy-first [Anki](https://apps.ankiweb.net/) add-on that keeps
you focused during flashcard reviews through humorous accountability: it
notices when you drift off mid-session and (lovingly) calls you out.

> **Status: Phase 1 (review session tracking).** The add-on tracks review
> sessions in memory and detects inactivity (default: 60 s without review
> activity). For now it only *logs* what it notices. Interventions come in a
> later phase. See the [roadmap](docs/ROADMAP.md).

## Privacy in one paragraph

Anki Bully runs locally. It never uses your webcam, microphone or screen
contents, never records keystrokes or which other apps or sites you use, never
reads card content, and needs no account or cloud service. Full details:
[docs/PRIVACY.md](docs/PRIVACY.md).

## Compatibility

| | |
|---|---|
| Anki | 25.07 or newer (`min_point_version` 250700). Hooks verified against the 25.07 source; tested end-to-end on the installed **26.9.4** macOS build. |
| Qt | PyQt6 via `aqt.qt` |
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
    session.py         Review session tracker + inactivity detection
  integration/         Thin Anki/Qt glue; the only place that talks to Anki
    addon.py           Setup/teardown, hook registration, live config reload
    session_controller.py  Hook callbacks + inactivity timer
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
