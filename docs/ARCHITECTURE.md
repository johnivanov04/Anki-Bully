# Architecture

## Goals

1. **Testable without Anki.** Most logic, like timing thresholds, adaptive
   statistics and message selection, should be plain Python that pytest can
   exercise in milliseconds.
2. **Thin Anki surface.** Anki's APIs change between releases. Keeping every
   `aqt`/`anki` call in one small layer makes upgrades cheap.
3. **Privacy by construction.** Data that is never captured can't leak. See
   [PRIVACY.md](PRIVACY.md).

## Layers

```
            ┌──────────────────────────────────────────────┐
  Anki ───▶ │ anki_bully/__init__.py  (entry point)        │
            │   only acts when aqt.mw exists               │
            └──────────────────┬───────────────────────────┘
                               ▼
            ┌──────────────────────────────────────────────┐
            │ anki_bully/integration/  (Anki/Qt glue)      │
            │   reads config, registers gui_hooks, shows   │
            │   UI; translates Anki events → core calls    │
            └──────────────────┬───────────────────────────┘
                               ▼
            ┌──────────────────────────────────────────────┐
            │ anki_bully/core/  (pure Python, typed)       │
            │   config parsing; later: session state,      │
            │   inactivity model, message selection        │
            └──────────────────────────────────────────────┘
```

Dependencies point downward only. `core` never imports `integration`, `aqt`,
`anki` or Qt (enforced by `tests/test_architecture.py`).

### Entry point (`anki_bully/__init__.py`)

Anki imports the add-on folder as a Python package. The entry point tries
`from aqt import mw` and returns early if `aqt` is missing or `mw is None`.
This keeps `import anki_bully` side-effect free in tests and tooling, even
when the `aqt` package is installed for type hints.

### Integration (`anki_bully/integration/`)

- Receives the main window (`mw`) as a parameter instead of importing it, so
  tests can pass a fake object.
- Imports `aqt` types only under `TYPE_CHECKING`.
- Uses `mw.addonManager.getConfig(__name__)` for configuration and
  `mw.addonManager.get_logger(__name__)` for logging. Anki writes add-on logs to
  `<Anki2>/logs/addons/<addon>/`.
- Future phases register `aqt.gui_hooks` here, such as
  `reviewer_did_show_question`, `reviewer_did_answer_card`, `state_did_change`
  and `profile_will_close`. All of these were verified to exist in Anki's
  `genhooks_gui.py`.

### Core (`anki_bully/core/`)

- `config.py`: turns Anki's untyped config dict into a frozen `AddonConfig`.
  Invalid or unknown values never raise. They fall back to defaults and are
  returned as warnings, which integration logs. A typo in the config editor
  must never break Anki's startup.

## Key decisions

| Decision | Rationale |
|---|---|
| Minimum Anki 25.07 (`min_point_version` 250700) | First release verified to bundle Python 3.13 and to have `AddonManager.get_logger`. Avoids supporting the older Python 3.9 era. |
| Python ≥ 3.12 syntax | Matches local dev (3.12) and Anki's bundled 3.13. CI tests both. |
| No runtime dependencies | Anki add-ons can't reliably install packages. Anki already ships Qt and a stdlib. |
| `aqt` is an optional dev group | Tests and CI's main job don't need ~200 MB of Qt. A separate CI job type-checks against the real `aqt` to catch API drift. |
| Frozen dataclasses, no config framework | Small and explicit. Revisit only if config grows substantially. |
| Folder name `anki_bully` | A valid module name. AnkiWeb installs use a numeric folder name, so code relies on relative imports and `__name__`, never the literal name. |

## Future: mobile companions

`mobile/` will hold Android and iOS apps. The planned boundary: phones send
only minimal, content-free events (for example `{"type": "distraction",
"ts": ...}`) to the desktop add-on over the local network after explicit
pairing, with no cloud relay required. The protocol will be specified as a
versioned document before either side is implemented, and its parsing will
live in `core/` so it can be tested without Anki.
