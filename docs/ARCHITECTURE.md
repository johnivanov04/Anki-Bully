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
            │   config, session tracker, adaptive stats,   │
            │   focus-loss + incident model (fake-able     │
            │   monotonic clock)                           │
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
- `session_controller.py`: `ReviewSessionController` holds the hook callbacks,
  the Qt application-state slot and the poll timer. It has no Anki or Qt
  imports. It gets these as callables, so it is tested with fakes:
  - the main-window state
  - whether Anki is the active application
  - whether one of Anki's own dialogs is active
  - whether audio is playing
  - a timer factory

  It logs every distraction signal and passes it to optional
  `distraction_listeners`, where future interventions plug in.
- `addon.py` also owns the per-profile `TimingHistory`. It survives sessions
  and config changes, is cleared on `profile_will_close` and when tracking is
  disabled, and is never written to disk.

#### Hooks and signals used

| Hook | Signature (verified 25.07 source, 26.9.4 installed) | Effect |
|---|---|---|
| `state_did_change` | `(new_state, old_state)` | `review` starts a session; any other state ends it, except `resetRequired` |
| `reviewer_did_show_question` | `(card)` | Starts a session if needed; starts or keeps the card's timing |
| `reviewer_did_show_answer` | `(card)` | Records the answer reveal |
| `reviewer_did_answer_card` | `(reviewer, card, ease)` | Records the grade and the card's timing |
| `reviewer_will_end` | `()` | Ends the session (fired from `Reviewer.cleanup()`) |
| `profile_will_close` | `()` | Ends the session, stops the timer, clears the adaptive history (profile switch and app quit) |
| Qt `QGuiApplication.applicationStateChanged` | `(state)` | Anki became the active app, or stopped being it: focus-loss detection |

The following are polled once per tick. These are public APIs that Anki itself
uses, and they were verified in the 25.07 source and in the installed 26.9.4:

| API | Used for |
|---|---|
| `mw.app.applicationState()` | Is Anki the active application? Nothing about other apps is read. |
| `mw.app.activeWindow()` | Is one of Anki's *own* windows (Browse, Edit, Card Info, deck options, ...) active? Returns `None` when Anki isn't active. |
| `aqt.sound.av_player.current_player` | Is card audio playing? Polling can't get stuck the way a missed "end" hook could. |

Ordering matters. When entering review, Anki sets `mw.state = "review"` and
shows the first question *before* `state_did_change` fires, so whichever
event arrives first starts the session. Starting a session is idempotent.
When leaving review, `reviewer_will_end` fires before `state_did_change`, and
ending a session is idempotent too. Question events are ignored unless
`mw.state == "review"`.

The add-on only observes. It never uses the `reviewer_will_answer_card`
filter or anything else that could change scheduling, and it never writes to
the collection.

#### Poll timer

While a session is active, a repeating 1-second timer created with Anki's
`mw.progress.timer(..., parent=mw)` polls the tracker. The timer runs on the
Qt event loop, so it never blocks the UI, and each tick does a few float
comparisons. Anki skips ticks while a progress dialog is open or no
collection is loaded. The tracker uses that behavior: a gap between polls
longer than 3 s means Anki was busy, not the user idle (see below). The timer
exists only during a session. It is stopped and `deleteLater()`'d when the
session ends, the profile closes, or the add-on is reconfigured.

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
  answer revealed or a card graded. When idle time reaches the current
  phase's threshold (`>=`), one `INACTIVITY` signal is emitted. Nothing more
  is emitted until new activity resets the idle period.

  In Phase 2 the tracker also coordinates the modules below. It locks each
  phase's threshold when the phase begins, and it submits every finished
  question or answer phase as an observation, flagged with anything that may
  have contaminated it.
- `adaptive.py`: robust statistics and the rolling history (next section).
- `focus.py`: `FocusLossDetector` reports one signal per uninterrupted
  absence from Anki that reaches the grace period (default 5 s), and re-arms
  when Anki becomes active again.
- `distraction.py`: the unified `DistractionEvent` and incident grouping
  (below).
- `common.py`: the shared `Clock` and `ReviewPhase` types.

### Adaptive inactivity detection

Per timed phase (question and answer separately), the add-on keeps a bounded
rolling window of the last **100** eligible durations and computes:

```
threshold = clamp(median + k × 1.4826 × MAD,  25 s, 180 s)     k = 3
```

MAD is the median absolute deviation, and 1.4826 × MAD estimates the
standard deviation for normal data. Median and MAD tolerate up to ~50%
outliers, whereas a mean/SD rule would be dragged by every long absence.

- **Cold start:** until a phase has **20** eligible observations, it uses
  the configured fixed `inactivity_threshold_seconds` (default 60 s). Each
  phase switches independently. The `waiting` phase always uses the fixed
  value.
- **Locked per phase:** the threshold is computed when a question or answer
  phase begins and doesn't change until the next phase, even if the history
  changes meanwhile.
- **Zero MAD** (identical durations) gives a threshold equal to the median.
  The 25 s floor keeps it sensible.
- **Invalid data** (non-finite, ≤ 0, or over 1 hour) is never recorded.
- **Fixed mode** (`adaptive_inactivity: false`) always uses the fixed value.
  Observations are still collected, so switching back doesn't start cold.
- **Lifetime:** in memory only. The history survives review sessions and
  config changes within a profile, and is cleared when the profile closes or
  tracking is disabled.

All of these numbers are **provisional engineering defaults, not empirically
validated values.** They are constants in `AdaptiveSettings` (only the
on/off switch is user-configurable).

#### Which observations are eligible

| Phase was... | Outcome |
|---|---|
| Clean | `recorded` |
| Over its threshold, with no other evidence (stayed in Anki, no dialog) | `recorded_slow`, capped at **2× its threshold** |
| Away from Anki for ≥ the grace period in total, or a focus-loss signal fired | `excluded_focus_loss` |
| Interrupted: an Anki dialog was active, Anki was busy (poll gap), or the question reappeared after the reveal | `excluded_interrupted` |
| Abandoned (card skipped or buried, session ended, graded from the question side) | not observed |
| Invalid timing | `excluded_invalid` |

**Why phases over the threshold are capped, not excluded.** If every phase
that exceeded the threshold were dropped, the history would be censored at
the threshold. The median and MAD would then be biased low, so each
recomputation would lower the threshold, and the threshold could never
adapt to legitimately slower study, such as a harder deck. Instead,
inactivity-only phases are kept as `min(duration, 2 × threshold)`, which
works as follows:

- If you genuinely slow down, the capped values pull the median up. Each
  rise in the threshold raises the cap, so the threshold climbs step by step
  (each step at most doubles the cap) until it covers your new pace. A test
  simulates a jump from ~10 s to 60–80 s cards and checks that the threshold
  converges.
- A 15-minute daydream with Anki still in front contributes at most
  2× threshold, not 900 s.
- **Trade-off:** frequent in-app daydreaming does nudge the threshold
  upward. It is bounded by the 180 s ceiling, the median's robustness, and
  the 100-observation window rolling over. Phases with *positive* evidence
  of non-study time (focus loss, dialogs, busy Anki) are excluded entirely,
  because they say nothing about study speed.

### Legitimate interruptions

| Situation | Detection | Effect |
|---|---|---|
| Anki dialog (Browse, Edit, Card Info, deck options, ...) | `activeWindow()` is an Anki window other than `mw` | Idle clock paused; phase excluded; **not** a focus loss, because Anki is still the active app |
| Audio playback | `av_player.current_player` | Idle clock paused; phase kept, with audio time subtracted from its duration |
| Progress dialog or busy UI thread | Gap of more than 3 s between 1 s polls (Anki skips add-on timer ticks during progress) | Gap removed from idle time; phase excluded |
| Gap while Anki is in the background | — | **Not** absorbed: macOS may throttle background timers (App Nap), and that time away is real |
| Anki re-showing the current question | Same card, still on the question side | Phase, timing and locked threshold kept. Real Anki 26.9.4 shows the first card twice when entering review. |

Pauses are sampled once per poll, so they start and end with up to 1 s of
error.

### Unified distraction events

A `DistractionEvent` carries the following, and never a card, note, deck or
application identifier:
- `kind`: `inactivity` or `focus_loss`
- the session and incident numbers, and whether this signal opened the incident (`new_incident`)
- the phase
- the monotonic time of detection
- the elapsed idle time or time away
- the threshold that was exceeded and its source: fixed, adaptive, or the grace period

**Overlap rule.** An *incident* is one distraction period. It opens with
the first signal from any detector and closes when the user resumes review
activity while Anki is active. Returning to Anki without reviewing keeps it
open. Review events that fire while Anki is in the background (e.g. Anki's
auto-advance) don't close it either. Later signals in the same period carry
the same `incident_id` with `new_incident=False`. So "left Anki for two
minutes" produces a focus-loss signal and then an inactivity signal, which
is one incident and two signals. Both are logged, but session summaries count
it once. Consumers such as future interventions should act only on
`new_incident` events.

**Extending it.** New detectors, such as a paired phone, add a
`DistractionKind` and call `ReviewSessionTracker.record_distraction()`. The
signal then joins the open incident automatically. Interventions subscribe
through the controller's `distraction_listeners`.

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
| Focus loss from `applicationStateChanged`, not window focus | It is the only signal that cleanly separates "left Anki" from "moved to another Anki window". It needs no knowledge of other apps. |
| Dialogs, audio and busy-detection by polling public state | A missed "end" hook can't wedge the detector. Each poll is O(1). This avoids patching Anki internals. |
| Incidents close on review activity, not on returning to Anki | A quick look back at Anki between two absences is still one distraction period. |
| Adaptive parameters as code constants | They are provisional. Exposing six statistical knobs before validation would be premature, so only on/off is configurable. |
| Live config reload | `setConfigUpdatedAction` tears down and reinstalls. A session in progress ends as `reconfigured` and a new one starts if still reviewing. Session numbers continue across reinstalls. |
| Folder name `anki_bully` | A valid module name. AnkiWeb installs use a numeric folder name, so code relies on relative imports and `__name__`, never the literal name. |

## Future: mobile companions

`mobile/` will hold Android and iOS apps. The planned boundary: phones send
only minimal, content-free events (for example `{"type": "distraction",
"ts": ...}`) to the desktop add-on over the local network after explicit
pairing, with no cloud relay required. The protocol will be specified as a
versioned document before either side is implemented, and its parsing will
live in `core/` so it can be tested without Anki.

## Known limitations (Phase 2)

- **Statistics are provisional.** k = 3, the 25–180 s clamp, the 100/20
  window sizes and the 2× cap are engineering defaults, not values fitted to
  real usage.
- **Duration ≠ attention.** A slow phase in which the user stayed in Anki is
  ambiguous. Such phases are learned with a cap, which also lets frequent
  in-app daydreaming nudge the threshold upward (bounded by 180 s).
- **Card-to-card variation is ignored.** Thresholds are per phase, not per
  deck or card type, so a long card in a mostly-short deck can trigger
  inactivity.
- **1 s sampling.** Dialog, audio and busy states are polled, so pauses and
  detections can be off by up to about 1 s. Focus changes are exact, but
  their grace period is checked on the next poll.
- **Minimizing without switching apps.** If Anki is minimized but remains
  the active application (no other app clicked), Qt still reports it as
  active, so this is not a focus loss. Inactivity detection still applies.
- **Any Anki window pauses detection.** Leaving the Browser open in front
  for an hour is treated as legitimate Anki work.
- **Auto-advance and audio.** Anki's auto-advance counts as review activity.
  Audio pauses the idle clock for as long as it plays.
- **In-memory history** starts cold each time Anki starts or the profile is
  switched.
- **Headless verification limits.** Offscreen Qt can't switch applications,
  so end-to-end tests drive `applicationStateChanged` with a stubbed
  `applicationState()`. Real app switching is covered by the manual
  checklist in DEVELOPMENT.md.
