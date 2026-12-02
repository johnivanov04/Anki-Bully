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
            │   config parsing, review session tracker,    │
            │   inactivity detection (injected clock)      │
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
- `addon.py`: `setup()` loads config and installs tracking. It always tears
  down a previous installation first, so repeated initialization never
  duplicates hooks or timers. It registers `setConfigUpdatedAction`, so saving
  the config dialog re-applies settings immediately. `aqt.gui_hooks` is
  imported inside functions only, which lets tests substitute a fake `aqt`.
- `session_controller.py`: `ReviewSessionController` holds the hook callbacks
  and the inactivity timer. It has no Anki imports. It gets the main-window
  state and a timer factory as callables, so it is tested with fakes.

#### Hooks used (Phase 1)

| Hook | Signature (verified 25.07 source, 26.9.4 installed) | Effect |
|---|---|---|
| `state_did_change` | `(new_state, old_state)` | `review` starts a session; any other state ends it, except `resetRequired` |
| `reviewer_did_show_question` | `(card)` | Starts a session if needed; starts or keeps the card's timing |
| `reviewer_did_show_answer` | `(card)` | Records the answer reveal |
| `reviewer_did_answer_card` | `(reviewer, card, ease)` | Records the grade and the card's timing |
| `reviewer_will_end` | `()` | Ends the session (fired from `Reviewer.cleanup()`) |
| `profile_will_close` | `()` | Ends the session and stops the timer (profile switch and app quit) |

Ordering matters. When entering review, Anki sets `mw.state = "review"` and
shows the first question *before* `state_did_change` fires, so whichever
event arrives first starts the session. Starting a session is idempotent.
When leaving review, `reviewer_will_end` fires before `state_did_change`, and
ending a session is idempotent too. Question events are ignored unless
`mw.state == "review"`.

The add-on only observes. It never uses the `reviewer_will_answer_card`
filter or anything else that could change scheduling, and it never writes to
the collection.

#### Inactivity timer

While a session is active, a repeating 1-second timer created with Anki's
`mw.progress.timer(..., parent=mw)` asks the tracker whether the session is
idle. The timer runs on the Qt event loop, so it never blocks the UI. Each
tick does a few float comparisons. Anki skips ticks while a progress dialog
is open or no collection is loaded. The timer exists only during a session:
it is stopped and `deleteLater()`'d when the session ends, the profile
closes, or the add-on is reconfigured.

### Core (`anki_bully/core/`)

- `config.py`: turns Anki's untyped config dict into a frozen `AddonConfig`.
  Invalid or unknown values never raise. They fall back to defaults and are
  returned as warnings, which integration logs. A typo in the config editor
  must never break Anki's startup.
- `session.py`: `ReviewSessionTracker`, a small state machine for one review
  session at a time:
  - Phases: `waiting → question → answer → waiting`.
  - Per-card timing, measured from when the question appears: time to reveal
    and time to grade.
  - Completed-review count, session duration, and an inactivity check.
  - Time comes from an injected monotonic `Clock` (`time.monotonic` by
    default), so tests use a fake clock and never sleep.
  - Events that don't fit the current state (no session, wrong card,
    duplicate reveal or grade) are ignored and don't count as activity.
  - Showing the question of the card already on screen again, which Anki does
    after an edit, keeps that card's timing.

  **Inactivity rule:** activity is a session start, a question shown, an
  answer revealed or a card graded. When idle time reaches the threshold
  (`>=`), `check_inactivity()` returns one `InactivityEvent`. It returns
  nothing more until new activity resets the idle period.

## Key decisions

| Decision | Rationale |
|---|---|
| Minimum Anki 25.07 (`min_point_version` 250700) | First release verified to bundle Python 3.13 and to have `AddonManager.get_logger`. Avoids supporting the older Python 3.9 era. |
| Python ≥ 3.12 syntax | Matches local dev (3.12) and Anki's bundled 3.13. CI tests both. |
| No runtime dependencies | Anki add-ons can't reliably install packages. Anki already ships Qt and a stdlib. |
| `aqt` is an optional dev group | Tests and CI's main job don't need ~200 MB of Qt. A separate CI job type-checks against the real `aqt` to catch API drift. |
| Frozen dataclasses, no config framework | Small and explicit. Revisit only if config grows substantially. |
| A session is one uninterrupted stay in the review screen | Leaving review for any reason, including switching decks, finishing the queue, closing the profile or quitting, ends the session. `resetRequired` is transient and doesn't. |
| Card IDs held in memory only | Needed to recognise duplicate or repeated hook calls. They never leave the tracker: return values and logs contain no IDs or content. |
| Inactivity check via 1 s `mw.progress.timer` | Anki's recommended timer API: non-blocking, parented to `mw`, pauses during progress dialogs. 1 s granularity is ample for a threshold of at least 5 s. |
| Live config reload | `setConfigUpdatedAction` tears down and reinstalls. A session in progress ends as `reconfigured` and a new one starts if still reviewing. Session numbers continue across reinstalls. |
| Folder name `anki_bully` | A valid module name. AnkiWeb installs use a numeric folder name, so code relies on relative imports and `__name__`, never the literal name. |

## Future: mobile companions

`mobile/` will hold Android and iOS apps. The planned boundary: phones send
only minimal, content-free events (for example `{"type": "distraction",
"ts": ...}`) to the desktop add-on over the local network after explicit
pairing, with no cloud relay required. The protocol will be specified as a
versioned document before either side is implemented, and its parsing will
live in `core/` so it can be tested without Anki.
