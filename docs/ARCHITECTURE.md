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
            │   focus-loss + incident model, intervention  │
            │   decisions, messages, breaks, analytics     │
            │   records and reports (fake-able monotonic   │
            │   clock, injected randomness); storage.py is │
            │   the only module that touches files         │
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

  It logs every distraction signal, passes it to optional
  `distraction_listeners`, and forwards it to the intervention dispatcher.
  It also owns break mode (start, manual end, expiry checked on each tick).
- `interventions.py`: `InterventionDispatcher`, also free of Anki and Qt
  imports. It asks the core engine whether to intervene and executes the
  delivery plan through injected channels. Every channel call is wrapped so a
  failure is logged (by exception type only) and never reaches Anki.
- `delivery.py`: the only Qt code for interventions. It contains the Anki
  tooltip, `TrayNotifier` (`QSystemTrayIcon`) and `QtSpeaker`
  (`QTextToSpeech`).
- `voice.py` (Phase 5.2B): the `VoiceChannel`, the one voice channel that
  every spoken message goes through. It plays bundled natural-voice
  recordings with `QtClipPlayer` (Qt Multimedia, imported lazily, playback
  classes only) and falls back to `QtSpeaker` for everything else. See
  [VOICE.md](VOICE.md).
- `menu.py`: **Tools → Anki Bully**. It holds Settings…, an Enabled toggle,
  a break-status line, the three break lengths and "End break now". It is
  installed once per `setup()` and stays while the add-on is disabled, so the
  add-on can be switched back on. It refreshes on `aboutToShow`, so it needs
  no timer.
- `settings_dialog.py` (Phase 4): the native Qt settings window. It's only
  imported inside Anki and by the Qt tests.
- `previews.py` (Phase 4): Test voice and Test notification. They are
  Qt-free and go straight to the shared delivery channels.
- `analytics.py` (Phase 5): `ProfileData`, the open profile's local data
  (focus analytics and remembered timings), and the storage `Worker`. Qt-free.
- `companion_link.py`, `companion.py`, `pairing_window.py` (Phase 6C): the
  phone companion's TLS listener (the only module allowed `socket`/`ssl`),
  the service that ties it to the add-on's lifecycle, and the pairing
  window. See [Phone companion](#phone-companion-phase-6c).
- `report_window.py` (Phase 5): the native Focus Report. `layout.py` holds
  the layout helpers it shares with the settings window, and
  `data_actions.py` the export/delete/reset confirmations both use.
- `addon.py` also owns the shared `VoiceChannel` (wrapping the one
  `QtSpeaker` and, once needed, the one media player) and `TrayNotifier` (one
  voice channel and one tray icon, used by live interventions and previews),
  the single settings window and Focus Report, the per-profile
  `TimingHistory` and `BreakTimer`, and the open profile's `ProfileData`.
  The history and break survive sessions and config changes and are cleared
  on `profile_will_close` and when the add-on is disabled. The break is never
  written to disk; the history only with `persist_adaptive_history` (Phase 5,
  below). It installs the menu and builds the intervention dispatcher from
  config. Teardown removes the menu, stops speech, and hides and deletes the
  tray icon.

#### Hooks and signals used

| Hook | Signature (verified 25.07 source, 26.9.4 installed) | Effect |
|---|---|---|
| `state_did_change` | `(new_state, old_state)` | `review` starts a session; any other state ends it, except `resetRequired` |
| `reviewer_did_show_question` | `(card)` | Starts a session if needed; starts or keeps the card's timing |
| `reviewer_did_show_answer` | `(card)` | Records the answer reveal |
| `reviewer_did_answer_card` | `(reviewer, card, ease)` | Records the grade and the card's timing |
| `reviewer_will_end` | `()` | Ends the session (fired from `Reviewer.cleanup()`) |
| `profile_will_close` | `()` | Ends the session, stops the timer, saves and closes the profile's local data (Phase 5), then clears the adaptive history (profile switch and app quit) |
| `profile_did_open` | `()` (Phase 5) | Opens the new profile's local data and restores its remembered timings. Anki loads add-ons before the first profile opens, so this is how the first profile's data opens too |
| `addon_manager_will_install_addon` | `(manager, module)` (v0.3.0, in `addon.py`) | For this add-on only: closes the database files and holds new saves, so Anki can move `user_files` aside and replace the folder (Windows refuses while files are open). Anki documents this hook for exactly that |
| `addon_manager_did_install_addon` | `(manager, module)` (v0.3.0, in `addon.py`) | Releases the held saves (they also go ahead by themselves after 60 s) |
| `addons_dialog_will_delete_addons` | `(dialog, ids)` (v0.3.0, in `addon.py`) | If this add-on is being removed: `teardown()` at once (the session is saved, hooks, timers and menu removed), so nothing can write into the folder after it's gone |
| `av_player_did_begin_playing` | `(player, tag)` (Phase 5.2B, in `addon.py`) | Card audio started: stop Anki Bully's own voice (recording or system speech) at once. Observe only: Anki's player and queue are never touched |
| Qt `QGuiApplication.applicationStateChanged` | `(state)` | Anki became the active app, or stopped being it: focus-loss detection |
| Qt `QAction.triggered` (Tools → Anki Bully items) | `(checked)` | Start a 1/5/10-minute break, or end it |
| Qt `QMenu.aboutToShow` (Tools → Anki Bully) | `()` | Refresh "End break now (m:ss left)" and its enabled state |

The three add-on-manager hooks belong to the add-on as a whole, so they're
registered by `setup()` and removed by `teardown()` (they stay while the
add-on is switched off), unlike the review hooks above, which live on the
controller. Phase 3 adds no `gui_hooks`. Interventions run from the existing poll timer
and the application-state slot. Phase 5 adds `profile_did_open` and reports
session events to an observer from the existing callbacks.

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
- `interventions.py`: the `InterventionEngine` (every decision) and
  `plan_delivery` (channel choice). See below.
- `messages.py`: personalities, the built-in library, `CustomMessages`,
  `ShuffleBag` and `MessagePicker`.
- `settings.py` (Phase 4): `SettingsSession` (the dialog's model),
  `MessagePreview`, and the personality and privacy text.
- `breaks.py`: `BreakTimer`, a single deadline that takes `now` as an
  argument so one instance can outlive reconfiguration.
- `common.py`: the shared `Clock` and `ReviewPhase` types.
- `companion_protocol.py`, `companion_pairing.py`, `companion_hub.py`
  (Phase 6C): the phone companion's message schemas, pairing offers and
  key derivation, and the pure state machine for the paired phone
  (authentication results, replay and duplicate rejection, sessions,
  leases, monitoring status). No sockets and no threads; see
  [Phone companion](#phone-companion-phase-6c).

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
- **Lifetime:** in memory by default. The history survives review sessions
  and config changes within a profile, and is cleared when the profile
  closes or tracking is disabled. With `persist_adaptive_history` (Phase 5,
  off by default) it's also saved per profile and restored when the profile
  opens; see "Local data" below. The algorithm and its parameters are the
  same either way.

All of these numbers are **provisional engineering defaults, not empirically
validated values.** They are constants in `AdaptiveSettings` (only the
on/off switch is user-configurable).

#### Which observations are eligible

| Phase was... | Outcome |
|---|---|
| Clean | `recorded` |
| Over its threshold, with no other evidence (stayed in Anki, no dialog) | `recorded_slow`, capped at **2× its threshold** |
| Away from Anki for ≥ the grace period in total, or a focus-loss signal fired | `excluded_focus_loss` |
| Overlapped an intentional break (any part of it) | `excluded_break` |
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

**Incidents, detector episodes and interventions** are kept apart:

| Term | What it is | Starts | Ends |
|---|---|---|---|
| Focus-loss episode | One absence from Anki | Reported after the grace period | Anki is active again |
| Inactivity episode | One idle period | Reported at the threshold | Review activity, or the end of a reported absence (see below). Paused, not ended, while an Anki dialog or card audio is active. |
| Incident | One distraction period: the overlapping episodes | First reported episode | Review activity while Anki is active, **or returning to Anki from a reported absence** (Phase 3.1; not while the phone still reports a picked app), a break, or the session ending |
| Intervention | A message the add-on delivers | One per incident, plus optional reminders while it stays active | — |

Session summaries and escalation count incidents. The log's "N this
session" counts interventions.

**Overlap rule.** Later signals in an open incident carry its
`incident_id` with `new_incident=False`. "Left Anki for two minutes"
produces a focus-loss signal and then an inactivity signal: two signals,
one incident, at most one first intervention. Review events that fire while
Anki is in the background (e.g. auto-advance) don't close an incident.

**Returning to Anki (Phase 3.1).** Coming back from an absence that was
reported (lasted at least the grace period) resolves it:
- the focus-loss episode ends and the incident closes
- a new idle period starts at the return, so coming back is never
  immediately reported as inactivity

Leaving again is therefore a new incident after the grace period, even if no
card was graded, and staying idle after the return is judged as fresh
inactivity once the threshold passes. A return *before* the grace period
changes nothing. In Phase 3 an incident stayed open until review activity,
so a user switching back and forth without grading was one long incident
that could never get another intervention.

**Extending it.** New detectors, such as a paired phone, add a
`DistractionKind` and call `ReviewSessionTracker.record_distraction()`. The
signal then joins the open incident automatically, and interventions work
for it unchanged:
- the engine has no per-kind logic
- unknown kinds use each personality's generic messages until they get
  their own
- `custom_messages` needs a key for the new kind (a test enforces this)

### Interventions (Phase 3, level-triggered since 3.1)

```
every 1 s poll tick
  tracker.poll() ──▶ DistractionEvents (logged; listeners)
  tracker.distraction_state() ──▶ DistractionState(session, open incident, active episodes)
        │
        ▼
  InterventionEngine.evaluate(state) ─▶ intervene now? (first, after cooldown, reminder)
        │  core: cooldown, reminders, escalation, message choice; InterventionMemory
        ▼
  plan_delivery(settings, anki_active, card_audio, system_available)
        ▼
  InterventionDispatcher executes: tooltip / OS notification / held notice / speech
```

**Engine rules** (`core/interventions.py`). The engine doesn't react to
events. Every tick it is shown the current state and decides whether to
intervene **now**. Nothing is queued, and message text is composed at
delivery time for the distraction active at that moment.

1. **One first intervention per incident.** Overlapping detectors share the
   incident, so they share the intervention. When both are active, the
   message is for focus loss, the more specific one.
2. **Global cooldown** (default 30 s, 0–3600) after any intervention,
   across kinds and sessions.
3. **Cooldown recovery (3.1).** An incident that opens during the cooldown
   *waits*, logged once. When the cooldown ends it is re-evaluated: if any of
   its detector episodes is still active, it gets its intervention then
   ("after cooldown"). If it resolved first (return, review activity, break,
   session end), nothing is delivered and the log says so. Waiting doesn't
   extend the cooldown. An inactivity episode paused by an Anki dialog or
   card audio isn't "active", so the intervention waits until the pause ends.
4. **Persistent reminders (3.1, optional, off by default).** While the
   incident stays active after its intervention, a reminder is delivered
   every `reminder_interval_seconds` (default 30, minimum 10), never inside
   the cooldown. Reminders use "still ..." lines and stop the moment the
   incident resolves, the session ends, a break starts, or interventions are
   disabled. In-app notices replace each other, and the held notice is a
   single slot. Speech is skipped while still speaking, so reminders can't
   stack or overlap.
5. **Escalation** (optional, off by default) counts **incidents** in the
   review session, including ones that resolved while waiting, and never
   reminders. The level is `min(count, 3)`. Levels 2 and 3 append a
   count line. It never changes the personality.
6. **Disabled** (`interventions_enabled: false`): no dispatcher is built,
   and detection only logs.

**`InterventionMemory` (3.1)** holds what must survive the engine being
rebuilt when the config is saved:
- the last intervention time (the cooldown)
- the session's incident and intervention counts (escalation)
- the current incident's intervention state

`addon.py` owns it, next to the timing history and the break timer.

Saving the config mid-review still ends the session (`reconfigured`) and
starts a new one. That session end is flagged `carry_over`, so the new
session continues the counts. The cooldown timestamp is always kept, and is
measured against the *new* cooldown duration. New personality, volume,
channels and cooldown apply immediately.

The save itself never produces an intervention:
- the user is in the config dialog, which pauses detection
- the new tracker starts with no open incident
- a carried-over session is only adopted by the session started immediately
  by the save

Memory is reset on profile close, when the add-on is disabled, and when
interventions are disabled.

**Messages** (`core/messages.py`):
- Friendly, Strict and Ruthless each have 16 messages per distraction kind,
  5 generic messages, and 3 escalation lines per level. Custom messages
  are mixed in, or used alone with `personality: "custom"`, which falls back
  to Friendly where the user has none.
- Each pool is drawn through a **shuffle bag**: every message once per
  round, with no immediate repeat across rounds. The `random.Random` is
  injected for deterministic tests.
- **Content rules** are enforced by tests:
  - Inactivity messages never claim the user left Anki.
  - Focus-loss messages never guess what they switched to.
  - Messages are phase-neutral, since they can appear on either side of a card.
  - Only escalation lines mention repetition. Only reminder lines say
    "still", and they're only used while the distraction continues.
  - Profanity appears only in Ruthless.
  - No slurs, ability or intelligence insults, threats or self-harm.
- Custom messages are used verbatim (no formatting), at most 50 per key
  and 200 characters each.

**Delivery channels:**

| Channel | Mechanism | When | Status |
|---|---|---|---|
| In-app notice | `aqt.utils.tooltip(..., parent=mw)`, text HTML-escaped | Anki is the active app | Verified headless on Anki 25.7.5 and 26.9.4: shown, and Anki's active window and focus widget are unchanged. All platforms use Anki's own tooltip. |
| Held notice | The same tooltip, prefixed "While you were away:" | Anki was in the background and no OS notification was sent. Shown on return, within 10 minutes and in the same session. One slot: newer messages replace older ones, and breaks and session ends discard it. | Verified headless (driven app-state). |
| OS notification | `QSystemTrayIcon.showMessage`. The icon is created on first use and hidden at session end. | Anki in background, `system_notifications: true`, and the tray reports `isSystemTrayAvailable()` and `supportsMessages()`. Otherwise falls back to the held notice. | **Verified on macOS** by manual testing (Anki 26.9.4, delivered through Qt's `NSUserNotificationCenter` backend). Windows and Linux unverified. Offscreen Qt reports no tray, so headless runs exercise only the fallback. |
| Speech | `PyQt6.QtTextToSpeech.QTextToSpeech`: one engine, `say()` is asynchronous, volume 0–1 | `voice_interventions: true`. Skipped while card audio plays or while still speaking (see below). Stopped on session end, break start, profile close and teardown. | **Verified on macOS** by manual testing, in Anki and while another app is in front. Windows (SAPI/WinRT) and Linux (speech-dispatcher) unverified. |

**Speech playback state (3.1).** Measured on macOS with Qt 6.11's darwin
engine:
- **Under a Cocoa event loop** (real Anki): `say()` returns while `state()` is
  still `Ready`. `stateChanged(Speaking)` follows on a later event-loop turn
  (about 20 ms later), and `stateChanged(Ready)` when the utterance ends.
- **Headless** (offscreen or core-only): those callbacks never arrive, and
  `state()` stays `Ready` forever.

So `state()` alone can't prevent overlap. If it is used alone,
AVSpeechSynthesizer queues the next utterance and plays it late.
`QtSpeaker` therefore counts as busy from `say()` until either:
- the engine reports `Ready` after `Speaking` (Qt's completion signal), or
- a conservative estimate expires: 1 s + 2 words/s, clamped to 2–60 s. macOS
  speaks about 3 words/s, so the estimate errs long.

A new message is never spoken while busy. Its speech is skipped, not queued,
while the visual channels still run.

None of the channels calls `activateWindow()`, `raise_()` or opens a modal
dialog. The tooltip is a `Qt.ToolTip` window, Anki's own mechanism for
transient notices during reviews. It doesn't take keyboard focus, so review
shortcuts keep working. A new notice replaces the old one, so notices never
stack.

### Break mode (Phase 3)

`ReviewSessionTracker.suspend_detection()` / `resume_detection(app_active)`:

- **While suspended:** polls return nothing, focus changes are ignored, and
  `record_distraction` is refused. Review events still update card timing
  and review counts. Any open incident is closed.
- **Every phase that overlaps the break** is `excluded_break` and never
  enters the adaptive history, including the phase in progress when the
  break starts or ends.
- **On resume:** the idle clock, poll clock, focus detector and incidents
  restart from that moment. You get a full threshold, or a full grace period
  if Anki isn't in front, before anything is reported, so time spent on the
  break is never punished.
- **Suspension is tracker-wide, not per session.** A session started
  during a break begins suspended.

The controller starts breaks from the menu, checks expiry on every poll and
before a session starts, and shows short confirmation notices. The break
lives in `addon.py`:

| Event | Effect on a break |
|---|---|
| Reconfiguration | Kept. The new tracker starts suspended. |
| Leaving review | Kept. |
| Profile close | Cancelled. |
| Disabling the add-on | Cancelled. |
| Quitting Anki | Discarded (never saved). |

## Settings interface (Phase 4)

```
Tools → Anki Bully → Settings…  ─┐
Add-ons → Config (setConfigAction)┤──▶ addon.open_settings() ──▶ one SettingsWindow (non-modal)
                                  │        (already open → raise it)
SettingsWindow (Qt widgets) ◀──binds──▶ SettingsSession (core: draft, validate, serialize)
   Save ─▶ addon.save_config(raw) ─▶ mw.addonManager.writeConfig ─▶ addon.apply_config(raw)
   Test voice / notification ─▶ PreviewService ─▶ shared QtSpeaker / TrayNotifier / tooltip
JSON editor (Shift+Config) ─▶ setConfigUpdatedAction ─▶ addon.apply_config(raw)
                                                      └─▶ open window: "changed elsewhere"
```

**Layout.** A master "Enable Anki Bully" switch above five tabs (Your data
was added in Phase 5; see "Local data" below):
- **Personality:** the four personalities with descriptions, and Ruthless's
  profanity warning. Examples come from the real library: three at a time,
  "Show more", and a switch between inactivity and switching away. Then the
  custom message editor: a category selector (any / inactivity /
  focus_loss) and Add / Edit / Remove with inline editing.
- **Detection:** adaptive learning, explained including the cold start; the
  fixed threshold; focus-loss detection; the grace period.
- **Alerts:** interventions on/off; in-app notices; OS notifications,
  labelled experimental and macOS-only verified; voice with a volume slider;
  Test voice and Test notification; cooldown; persistent reminders and their
  interval; escalation.
- **Privacy:** the `PRIVACY_POINTS` text.

Save (the default button), Cancel (also Esc and the close button) and
Restore Defaults sit at the bottom, with a status line above them.

**Model, not widgets, holds the rules.**
- `SettingsSession` loads the dict Anki stores (defaults merged with
  `meta.json`) through `parse_config`.
- Edits are checked against `NUMBER_RANGES`, the same ranges the parser
  enforces. Spin boxes use exactly those ranges, so there are no UI-only
  limits.
- Custom messages are checked with `custom_message_problem`, the parser's
  own rule. Blank entries are dropped; entries that are too long, or too
  many, block saving with a message that never quotes the text.
- Saving serializes with `config_to_raw`. It writes exactly what
  `config.json` and the JSON editor use, keeps keys this version doesn't
  know, and re-parses the result as a final check.
- Restore Defaults only changes the draft; Save is still needed. Cancel
  discards the draft.

**Conflicts.** The session keeps a snapshot of what it loaded:
- If the stored config changes while the window is open (JSON editor, menu
  toggle), the window shows a "changed elsewhere" banner with Reload.
- At save time, a mismatch asks the user to choose between Save mine,
  Reload and Cancel. Saving with nothing changed writes nothing.

**Applying without disruption.** `apply_config` compares old and new:
| What changed | Effect |
|---|---|
| Nothing | Logged, nothing else. No session restart, no detector reset. |
| Only non-tracking settings (personality, messages, alerts, cooldown, reminders, escalation, volume) | A new dispatcher is swapped into the running controller. The session, its detection timers and open incident, the break, the cooldown and escalation all continue. |
| A `TRACKING_FIELDS` setting (`enabled`, thresholds, adaptive, focus-loss detection or grace) | Tracking is reinstalled. A session in progress ends as `reconfigured`, and Phase 3.1 carry-over keeps the cooldown and escalation. The break is kept. |

**Previews** go straight to the shared delivery channels and never through
the engine or tracker, so they create no incident and don't touch the
cooldown, escalation, adaptive history or review counts (tested during a
live review).
- They use the draft personality, messages and volume, and work without a
  review session or while tracking is off.
- They share the one speech engine with live interventions. A preview is
  refused while anything is speaking, and live speech is skipped while a
  preview speaks, so the two never overlap. Previews also wait while card
  audio plays.
- Closing the window stops a preview still speaking (tagged, so live speech
  isn't cut), and hides a tray icon shown only for the preview.
- Unavailable backends are reported in the window, for example "OS
  notifications aren't available on this system".

**Add-ons → Config** uses `AddonManager.setConfigAction`. It was verified
identical in 25.7.5 and 26.9.4, and Anki documents it for add-ons that
manage their own config. Returning `False` makes Anki open its JSON editor,
so **Shift**+Config still reaches it. The JSON editor stays fully
compatible: same format, and its saves are applied and noticed by an open
window.

**Layout (Phase 4.1 polish).**
- **Sections:** bold headings (the dialog font, bolded) with tight, uniform
  spacing, instead of macOS group boxes and their heavy padding.
- **Descriptions:** one short line in a secondary font (92% of the dialog
  font, same theme color). Details such as the adaptive algorithm are in
  tooltips, which are also set as accessible descriptions so screen readers
  get them. The exact algorithm is documented under "Adaptive inactivity
  detection" above.
- **Size:** the window opens at 600×580, capped at 90%×85% of the screen's
  available area (`fit_size`). The minimum is 420×340. `fit_minimum_width`
  raises it only for what can't wrap or stack (the longest single word, a
  spin box), and the screen still caps it. Every tab fits at the default size
  (checked offscreen, and natively on macOS).
- **Narrow windows and large text (`layout.py`):** fonts and styles differ
  by platform, so nothing assumes a fixed width.
  - The rule: no control in a page may need its whole text on one line.
    A plain `QComboBox`, `QPushButton`, `QRadioButton` or `QCheckBox` is as
    wide as its longest text, and a label that doesn't wrap is as wide as
    its line. With large text any one of them made the page wider than the
    window (four rounds of Windows CI failures). A test enforces the rule;
    the only exception is the report's big tile values, which set the tile's
    minimum, so the tiles reflow into fewer columns instead.
  - Check boxes, radio buttons, combo boxes and push buttons are
    `WrapCheckBox`, `WrapRadioButton`, `WrapComboBox` and `WrapPushButton`.
    Each is the native control, drawn by the style, until it's narrower than
    its text. Then it wraps the text (the indicator, arrow or button frame
    stay native), so only its longest word must fit. The text itself is
    never changed or shortened.
  - Rows of controls are `Reflow`: side by side when they fit, otherwise
    stacked vertically. `fit="natural"` (the default) stacks as soon as the
    cells' natural widths don't fit; `fit="minimum"` keeps a row together
    while their minimums fit (a slider or a wrapping label can shrink).
    `vertical` aligns the cells (`"center"`, `"top"`, `"fill"`). A row's own
    contents margins (an indent) count toward its width. Two-column lists
    (privacy points, the report's breakdown) are `Reflow`s with `columns=2`.
  - Headings, labels and values wrap. A labelled field (Fixed threshold,
    Grace period, Cooldown) is a `Reflow` of a wrapping label (the field's
    buddy) and the field, placed where the platform places a form (centred on
    macOS). Not a `QFormLayout`: it gives a label its one-line width even
    where that's wider than the page, so the label was cut off (Windows CI,
    2.8× text). The tab bar scrolls if its tabs don't fit.
  - Around the pages, `FitChrome` stacks a window's button box vertically
    when its buttons don't fit in a row, and raises the window's minimum
    height to what wrapped banners and check boxes need at the current width
    (capped by the screen). At ordinary sizes neither happens.
  - Scrolling pages re-fit their height whenever their text rewraps
    (`_ScrollArea.fit_page`): Qt only re-measures on a resize or a size-hint
    change, so the bottom of a page could be cut off.
  - The Focus Report chooses its tile columns from the visible width and
    the tiles' real minimum.
  - **Limits.** A single word can't wrap: on an 800 px wide screen, the
    voice choice's word "(AI-generated)" plus the combo arrow and indent
    stops fitting at about 3.9× Windows text (9× here). On a short screen
    (800 px offscreen) at about 2.8× Windows text, the fixed parts (Enable
    check box, both warning banners, stacked buttons) can need more height
    than the screen has; the pages still scroll. Past these limits the
    accessible routes are the system's zoom or magnifier, or a larger
    screen; horizontal scrolling is deliberately not used.
  - Tests check geometry, not pixel sizes or column counts, which rightly
    differ per platform: nothing extends past the visible width, is
    squeezed below its minimum or is shorter than its wrapped text, in
    every offscreen Qt style, at 1.0×–2.8× text and at the text widths
    Windows CI produced (`qt_layout.WINDOWS_CI_TEXT`), at the minimum,
    default and a wide width, and over repeated resizing. The native macOS style needs a
    real window (Qt 6.9 crashes painting tabs with it offscreen, with or
    without this add-on), so it's checked in a hidden real window instead;
    see DEVELOPMENT.md.
- **Qt-created objects (crash prevention):** windows never keep Python
  references to objects that Qt itself created, such as a button box's
  standard buttons or a scroll area's scroll bars and viewport. PyQt can't
  tell when Qt deletes those, so a kept wrapper outlives its object and
  may later be handed back for a different widget at the same address;
  using it corrupts memory (a Linux CI crash). Look such objects up when
  needed. Both windows call `release_when_destroyed`, which drops every Qt
  reference a window object holds as soon as its dialog is destroyed (the
  object itself may live on until Python collects it). Connect signals to
  bound methods of widgets rather than closures that capture other widgets.
- **No child searches (crash prevention):** the add-on never calls
  `findChildren`/`findChild` (a test enforces it). PyQt implements them by
  wrapping every child object, layouts included, and keeping those whose
  *Python wrapper* has the requested type. A wrapper left over from a widget
  Qt has deleted (kept alive by any reference, even a garbage cycle waiting
  for collection, anywhere in Anki's process) still has its old type when Qt
  reuses the address. Windows CI proved it: `findChildren(QWidget)` returned
  a `QScrollBar` (or `QWidget`) wrapper on an object whose real class was
  `QBoxLayout`, and `isVisibleTo` on it was an access violation. So windows
  keep references to the widgets they create (`scroll_with_more` returns its
  scroll area), take a button box's buttons from `buttons()`, and set
  `autoDefault` on each button when it's made. The tests don't search either
  (Phase 5.2C, enforced): a search also wraps Qt's internal objects, which is
  how stale wrappers get made in the first place. They use the windows'
  references (`qt_layout.scroll_areas`, `button_box`, `all_widgets`) and walk
  layouts (`tests/qt_layout.laid_out`), checking composite controls as a
  whole. The only exception is the detector `qt_layout.mistyped_children`,
  which calls only `QObject` methods (safe on any wrapper of a live object).
- **Scrolling:** tabs scroll only vertically. Whenever content is clipped, a
  "More below ↓" button appears at the bottom of the tab; it scrolls down a
  page and disappears at the end. macOS overlay scroll bars are otherwise
  invisible until you scroll.
- **Personality tab:** the four personalities sit in a 2×2 grid (Ruthless is
  labelled "(profanity)"), with one line describing the selected one. The
  examples are a bullet list, and the custom-message list grows into the
  remaining space with Add / Edit / Remove beside it. Category names show
  message counts.
- **Alerts tab:** a Delivery section (channels, indented volume, test
  buttons), then a Timing section (cooldown, "Repeat … every N s" on one
  line, escalation).
- **Privacy tab:** a two-column list of bold point and short explanation.
- **Spin boxes:** fixed and equally wide. Labels next to a control grey out
  with it.
- **Tabs:** the default (not document-mode) `QTabWidget`, so each style
  draws its own tabs. macOS's document-mode tabs were flat and made the
  selected tab hard to see. A small gap (`SWITCH_GAP`) separates the master
  switch from the tab bar.

**Theme and accessibility.**
- The dialog uses native widgets and sets no colors, style sheets or
  palettes, so Anki's light and dark palettes apply (a test enforces this;
  verified headless in both themes).
- Warnings use the standard warning icon and bold text.
- Every control has a mnemonic or a labelled buddy. Save is the only
  auto-default button, so Enter saves.
- Tabs scroll, the window resizes, and Qt handles high-DPI scaling.
- It's non-modal: Anki stays usable, and detection pauses while it's the
  active window, as for any Anki dialog. It's built by composition (it holds
  a `QDialog`), which keeps strict mypy clean with and without `aqt`.

**Speech completion (Phase 4).** When an utterance's estimate runs out
without Qt confirming its end, `QtSpeaker` now calls `stop()` before
starting the next one, instead of assuming it finished. An engine that keeps
claiming "Speaking" 15 s past the estimate is treated as stuck and stopped
the same way. Overlap therefore never depends on the estimate being right.

**Headless test isolation (Phase 4).** `tools/headless/isolation.py` must run
before a test driver starts Anki. It:
- refuses base folders inside real Anki data folders, or folders it didn't
  create
- sets a random single-instance key, both in `ANKI_SINGLE_INSTANCE_KEY` and
  on `AnkiApp.KEY` (25.07 reads only the class attribute)
- replaces `AnkiApp.sendMsg` with a no-op, so the test Anki can never message
  another instance, on any version
- refuses to run if those internals aren't found

`tools/headless/run_phase4.py` drives the settings UI this way.

## Local data and the Focus Report (Phase 5)

Two opt-in features, both off by default and independent of each other:
**focus analytics** (`analytics_enabled`) and **remembered learned timings**
(`persist_adaptive_history`). What every number means is defined in
[ANALYTICS.md](ANALYTICS.md); what is stored and for how long, in
[PRIVACY.md](PRIVACY.md).

```
ReviewSessionController ──events──▶ addon._router ──▶ ProfileData (open profile)
  (session start/end, every tick,      │                 ├─ SessionRecorder (core): time categories,
   review events, distractions,        │                 │    incidents/episodes, response samples
   app activation, breaks, profile)    │                 ├─ TimingHistory (shared with detection)
InterventionDispatcher ──DeliveryReport┘                 └─ Worker thread ──▶ storage.py (SQLite)
                                                              ├─ profiles/<key>/analytics.sqlite3
Focus Report / Settings "Your data" ──hooks──▶ addon ─────────┘  └─ profiles/<key>/timings.sqlite3
```

**Separation.** Analytics only *receive* copies of what detection and the
intervention engine already decided. The controller calls its
`SessionObserver` after the tracker has handled an event, and wraps every
call, so an analytics failure is logged (by type) and never changes
detection, interventions or scheduling. Previews never reach the
dispatcher, so they're never counted.

**Modules.**

| Module | Role |
|---|---|
| `core/analytics.py` | `SessionRecorder`: one record per review session; `Observation` → time categories; incident/episode counting; response samples; config-restart continuation |
| `core/report.py` | Periods, totals, rates, comparisons, trend buckets, response medians, learning summary, formatting |
| `core/storage.py` | The only module that touches files: profile folders, `AnalyticsStore`, `TimingStore`, CSV export, deletion |
| `integration/analytics.py` | `ProfileData` (per profile: configure, record, checkpoint, restore, delete) and the `Worker` |
| `integration/report_window.py` | The Focus Report window and its trend chart |
| `integration/data_actions.py` | Export / delete / reset with confirmations, shared by both windows |
| `integration/layout.py` | Layout helpers shared with the settings window (Phase 4.1 rules) |

**Recording.** About once a second (on the existing poll tick), and on
review events, focus changes and break changes, the controller sends an
`Observation`: break, active detector episodes of an open incident, an Anki
dialog in front. The recorder gives each interval the category observed at
its start, so the five categories always sum to the session's duration.
Intervals longer than 3 s are "unobservable" (same rule as the tracker's
poll-gap detection) unless a break or a switch away was in progress.

**Threading and performance.** Every SQLite call runs on one worker thread
per profile (`ThreadWorker`, a daemon thread with a queue). The UI thread
only builds small immutable snapshots and queues them:

- **Writes:** a session's record at most every 60 s (`CHECKPOINT_SECONDS`)
  and at its end; timings when they changed, at most every 60 s, at session
  end and at profile close. Each write is one short transaction.
- **Reads** (opening the Focus Report, export, status, restoring timings)
  go through the same queue, so they see every earlier write. They open
  SQLite in read-only mode (`mode=ro`), so a read can never create, migrate,
  repair or set aside a file, whatever state it's in. The UI waits
  for them at most 2 s (10 s for export and delete) and shows an error
  rather than hanging. Queries read at most two periods of per-session rows
  through an index on the date: a few hundred rows for heavy daily use over
  a year.
- **Ticks** stay O(1): an observation is a few comparisons and additions.
- Nothing is created until a feature needs it. With both off, reviewing
  writes nothing and starts no thread; opening the Focus Report or the Your
  data tab starts the profile's worker only to look for saved data, and
  creates no file or folder.

**Schema** (SQLite, `PRAGMA user_version`):

```
analytics.sqlite3 (version 1)
  sessions(id INTEGER PRIMARY KEY, local_date TEXT, status TEXT, end_reason TEXT,
           total_seconds, focused_seconds, distracted_seconds, break_seconds,
           excluded_seconds, unobservable_seconds,
           distracted_inactivity_seconds, distracted_focus_loss_seconds,
           longest_focus_seconds REAL,
           review_attempts, incidents, episodes_inactivity, episodes_focus_loss,
           interventions, reminders, interventions_confirmed INTEGER)
    index on local_date
  responses(session_id → sessions.id ON DELETE CASCADE, kind TEXT, outcome TEXT,
            was_away INTEGER, resume_seconds REAL NULL, return_seconds REAL NULL)

timings.sqlite3 (version 1)
  samples(phase TEXT, position INTEGER, seconds REAL, PRIMARY KEY(phase, position))
```

Per-session aggregates, not event logs. The only finer-grained rows are
response samples (one per distraction that got a message), which a median
needs. There are no timestamps beyond the local date, and no IDs except
SQLite's own row IDs. Every `DistractionKind` has its own columns (a test
enforces it), so a new detector needs a migration.

**Schema changes.** `migrations` maps a version to its upgrade; all steps
and the new `user_version` run in one transaction, so a failed migration
leaves the old database untouched. A database from a *newer* add-on version
is never modified: reads return nothing, writes are refused, and the report
says so.

**Failures and recovery** (all non-fatal; the review continues):

| Situation | Behavior |
|---|---|
| Nothing stored yet | Reads find nothing; nothing is created until the first write |
| Corrupted analytics file, found while reading | Left exactly as it is (reads open SQLite read-only); the report says it couldn't be read |
| Corrupted analytics file, found when a session is saved | Set aside as `analytics.sqlite3.corrupt` (one slot), a fresh database started, and the report says so |
| Corrupted timings file | Deleted and started fresh (it's only a cache) |
| Invalid rows or timings | Skipped (counted in the log); timings must be finite, > 0 and ≤ 3600 s, for a known phase; at most 100 per phase kept |
| Locked | Waits up to 2 s, then that write fails; the next checkpoint writes the full record again |
| Read-only or full disk, missing folder | Writes fail and are logged; reading still works where possible |
| Anki quits unexpectedly | At most 60 s of the current record is lost. Its last checkpoint stays `in_progress` and is marked `incomplete` at the next write |
| Worker stuck | The UI stops waiting after the timeout; a profile switch waits at most 3 s |
| Slow export, delete or reset (e.g. the system holds the first write into a protected folder) | After 10 s the window says it continues in the background; it isn't cancelled, and its outcome is logged |
| Export fails | The message gives the reason ("can't write the export (PermissionError)"), the log records it, and no partial file is left. If it was replacing an existing file, the previous contents are written back (the CSV is prepared in memory first, and the file is written in place, which keeps macOS's save-dialog permission) |
| Opt-out or deletion while a save is running | The save re-checks just before committing and rolls back |
| Add-on update (Anki replaces the folder) | Files closed and saves held until the update reports back (at most 60 s) |
| Add-on removed while Anki runs | It stops before the folder goes; nothing recreates it |

**Lifecycle.**

| Event | Local data |
|---|---|
| Profile opens (`profile_did_open`, or first use after setup) | `ProfileData` created for that profile; remembered timings restored (saved ones before any already in memory) |
| Review session starts / ends | Record starts / is saved as `complete` (empty sessions < 10 s aren't saved) |
| Settings saved, tracking restarted (`reconfigured`) | The record continues in the new tracker session. A distraction still going isn't counted again. If no session follows, the record ends there |
| Analytics turned off | Recording stops at once; nothing more is queued, and saves already queued are dropped (a write generation is bumped); saved data stays. Turning Anki Bully off in the same save applies this before closing, so there's no final save |
| Remembered timings turned off | Saved copy deleted; learning continues in memory |
| Delete focus data | Record restarts from now (if on); saves queued from before are dropped; database and side files deleted |
| Profile closes | Session saved, timings saved, worker finishes (≤ 3 s), the Focus Report closes, then the history is cleared |
| Add-on disabled | Pending record finished, everything saved and closed; nothing recorded while disabled |

**Profiles.** Folders are keyed by a salted hash of the profile name (the
salt is random per installation), so profiles never share data and the
folder name doesn't reveal the profile. `ProfileData` is replaced whenever
the open profile's name changes, so a profile switch while the add-on is
disabled (no hooks) is still picked up on next use.

**Focus Report.** A non-modal window built by composition, one at a time
(like the settings window), refreshed when brought to the front. Periods:
Today, Last 7 days (the default), Last 30 days and All time. Eight summary
tiles reflow from four columns to two or one. Below them: a comparison line,
the trend chart (days, or weeks for long all-time spans), distractions by
detector, responses after a message, learned timings, and a caveat.

- **Chart:** a `QWidget` painted only with the palette's active highlight
  and text roles. Distraction is hatched, so the series don't rely on color.
  Hover or the arrow keys show a bar's numbers in a label under it, which
  screen readers read too.
- **Empty and partial states:**
  - analytics off with no data: an explanation and a button to Settings
  - an empty period
  - unreadable or newer-version data
  - saved data while analytics are off: a banner
  - rates under 5 min of study time: "—" with the reason
  - comparisons under 15 min: a note
  - response medians under 5 samples: "not enough data yet (n of 5)"
  - incomplete sessions: counted in the subtitle
- **Theme:** no colors, palettes or style sheets are set (a test checks the
  sources of `report_window.py`, `layout.py` and `data_actions.py`).

**Settings → Your data** holds both switches (applied on Save, like every
setting) and the immediate actions:
- Open Focus Report
- Export CSV…
- Delete focus data… (confirmed)
- Reset learned timings… (confirmed)

It also shows each phase's learning progress and the profile's storage
folder.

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
| Level-triggered interventions, evaluated every tick against the current state (3.1) | Cooldown recovery and reminders fall out of one rule, and nothing stale can ever be delivered, because there is no queue to go stale. Replaced Phase 3's "act on `new_incident` and drop it during the cooldown", which let a continuing distraction escape forever. |
| A reported absence ends its incident on return, and the idle clock restarts (3.1) | Re-arms focus-loss detection without grading, and keeps Phase 2's dedup within one absence. Restarting idle avoids punishing the return itself and avoids inactivity episodes with no incident. |
| `InterventionMemory` with session carry-over on config save (3.1) | Saving the config mid-review no longer resets the cooldown (a quick double message) or escalation. Profile close and disabling still reset it. |
| Settings model in `core/`, dialog only binds widgets (Phase 4) | Every rule (ranges, custom-message validation, serialization, conflicts) is unit-tested without Qt and shared with the parser, so the dialog can't drift from the JSON format. |
| Apply settings in place unless tracking settings changed (Phase 4) | Changing personality or alerts mid-review shouldn't end the session or reset detection timers. |
| One speech engine and one tray icon for live interventions and previews (Phase 4) | Previews can't talk over live messages, and there are never two tray icons. |
| Add-ons → Config opens the window, Shift+Config keeps the JSON editor (Phase 4) | Supported API in both versions, and the JSON editor stays reachable. |
| Speech busy-guard: Qt completion signal plus a length estimate (3.1) | Keeps the working QTextToSpeech backend, and stays correct when an engine reports state late or never. |
| Decisions in `core`, delivery in a Qt-free dispatcher, Qt only in `delivery.py` | Every decision is unit-tested without Qt. The Qt layer is a few thin, failure-tolerant adapters. |
| Anki's `tooltip` for in-app notices | Supported Anki API, non-modal, non-focusing, singleton. Matches how Anki reports its own transient events. |
| Hold the in-app notice instead of interrupting when Anki is in the background | Never raises Anki or steals focus. OS notifications are unverified, so the dependable fallback is showing the message when the user returns. |
| `QTextToSpeech` rather than `say`/PowerShell/`espeak` subprocesses | Bundled with Anki's PyQt6 on every platform. Asynchronous, cancellable and volume-controlled, with no shell or subprocess. It is the only direct `PyQt6` import (`aqt.qt` doesn't re-export it). |
| OS notifications opt-in and labelled experimental | They need a tray/menu-bar icon, and delivery hasn't been verified on any platform. |
| Escalation adds a count line instead of changing personality | Ruthless stays strictly opt-in, and the count is always true. |
| Break state in memory, kept across reconfiguration | Saving the config shouldn't end a break. A new profile or a disabled add-on starts clean. |
| Folder name `anki_bully` | A valid module name. AnkiWeb installs use a numeric folder name, so code relies on relative imports and `__name__`, never the literal name. |
| Analytics as per-session aggregates in SQLite | The report needs sums over sessions, never raw event streams. SQLite (standard library) gives transactions, versioning and safe concurrent reading; one file per feature per profile makes deletion complete. |
| Distraction time from detection, not from the episode start | Never reclassifies time already counted (checkpoints stay consistent), and doesn't count the normal thinking time below a threshold as distraction. Estimated focus is therefore generous; see ANALYTICS.md. |
| Sessions belong to the day they started | No splitting at midnight: robust to DST and clock changes, never double-counts. Long sessions over midnight count for the first day. |
| One response sample per distraction | Several messages (reminders) for one distraction would otherwise share one resumption. |
| A worker thread for storage | Keeps disk latency (fsync, locks) off Anki's UI thread; reads go through the same queue, so they see every earlier write. |
| Salted hash of the profile name for folders | Profiles stay separate, and the folder neither reveals the name nor links the same name across computers. |
| `user_files` (not the Anki profile folder) | Preserved on add-on updates, never synced, removed with the add-on, and never anywhere near the collection. |

## Phone companion (Phase 6C)

Off by default (`mobile_companion`). With it off, `addon.py` never creates
the service, so no socket exists. The design and its research are in
[MOBILE.md](MOBILE.md) (§15 is the as-built summary), the measurements in
[MOBILE-6B.md](MOBILE-6B.md), and the metrics in [ANALYTICS.md](ANALYTICS.md).

```
 phone ──TLS 1.2 ECDHE-PSK──▶ CompanionLink (worker threads; integration/companion_link.py)
                                  │ authenticated frames, under the link's lock
                                  ▼
                             CompanionHub (core/companion_hub.py, pure)
                                  │ PhoneSignal (+ study generation)
                                  ▼ bounded queue (64) → mw.taskman.run_on_main
                             CompanionService (integration/companion.py)
                                  ▼
          ReviewSessionController.phone_distraction / phone_episode_ended / phone_usage
                 │                                          │
   tracker.record_distraction(PHONE)               InterventionEngine.nudge
   (opens or joins the incident)                   (one reminder or dropped)
                 └──────────────▶ dispatcher / VoiceChannel (shared) ◀┘
```

- **Threads.** Accepting, handshakes and reading run on the link's worker
  threads; nothing there touches Qt or Anki. Signals reach the main thread
  only through `mw.taskman.run_on_main`, from a queue of at most 64. Each
  carries the study generation it was produced under; any study-state
  change bumps the generation, so a signal queued before a break, a session
  end or a profile switch is dropped on arrival.
- **Anki's `ssl`.** Importing `aqt` replaces `ssl.SSLContext` (truststore).
  The link builds a **fresh** context per connection from the original
  stdlib class (found through the MRO), sets no global or default state,
  and uses PSK callbacks only (Python 3.13+, as bundled with Anki 25.07+).
  A fresh context per connection also prevents TLS session resumption,
  which would skip the PSK callback. If the callbacks are missing, the
  service reports "This version of Anki can't run the phone companion" and
  stays off.
- **Listener lifetime.** `CompanionService.observe()` (called by the
  router on session start, break changes and session end) keeps the link
  listening only while pairing or studying off a break. The pairing window
  holds the listener open while a confirmation is pending.
- **Settings restarts.** `apply_config()` wraps a tracking reinstall in
  `begin_reconfigure()`/`end_reconfigure()`: the phone keeps its session
  token, and an open Android episode is re-emitted into the new tracker
  with its original start. `InterventionEngine.continue_incident()` then
  treats it as the incident that was open (its message count, reminder
  schedule and escalation step carry over through
  `InterventionMemory.carried`), and analytics count it once.
- **Lifecycle hooks.** No new `gui_hooks`. The service is started by
  `_apply_companion()` (from `_install`, `apply_config` and
  `profile_did_open`) and stopped by `_stop_companion()` (from
  `teardown()`, `profile_will_close`, `addon_manager_will_install_addon`,
  and when the setting is turned off). `addon_manager_did_install_addon`
  starts it again. `SessionObserver` gains `phone_usage`.
- **Credentials.** `core/storage.py` reads and writes
  `profiles/<key>/companion.json` (0600, atomic, no links followed). The
  service loads it when it starts and deletes it on Unpair or when the
  phone unpairs itself. Saving runs on the link's thread during pairing
  (one small file, before the phone is told it's paired); a failure aborts
  the pairing.
- **QR codes.** `vendor/qrcodegen.py` (Nayuki, MIT, 1.8.0), byte-identical
  to the PyPI wheel. `tools/package_addon.py` refuses to build or accept a
  package whose copy differs from the recorded SHA-256. It's the add-on's
  only third-party code; `vendor/__init__.py` records its provenance.
- **Privacy test.** `tests/test_settings_model.py` allows `socket` and
  `ssl` in `integration/companion_link.py` only, and checks that it only
  listens: exactly one `create_server`, no `create_connection`, `sendto`,
  `getaddrinfo` or HTTP, and `connect` only inside `local_address()` (a
  UDP route probe that sends nothing).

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

## Known limitations (Phase 3 and 3.1)

- **OS notifications are verified only on macOS.** Each is a separate
  Notification Center entry. Reminders are rate-limited by the cooldown and
  interval, but a long absence with reminders on leaves several entries.
  While enabled, an icon appears in the menu bar or system tray during
  sessions.
- **Speech is verified only on macOS.** If an engine never reports
  completion, the length estimate may hold back a reminder's speech for up
  to 60 s. The visual reminder still appears.
- **Messages are delivered no faster than detection.** Focus loss is
  reported after the grace period, and the cooldown recovery and reminders
  are checked once per 1 s tick.
- **Held notices are a recap.** If OS notifications are off or unavailable, the
  latest message is shown when you return ("While you were away:"), which is
  just after that distraction resolved.
- **Carry-over needs an immediate restart.** It applies only when saving
  the config restarts review immediately. Disabling and re-enabling
  interventions resets the counts.
- **Message rules are partly heuristic.** Tests catch the likeliest
  mistakes, but the library is reviewed by hand. Custom messages are the
  user's responsibility.
- **Another Anki tooltip replaces ours.** Anki's own transient notices (for
  example "Card buried") replace ours, and vice versa.
- **Anki 25.7.5 ignores `ANKI_SINGLE_INSTANCE_KEY`**, so one 3.1 test run
  raised the user's Anki window. Fixed in Phase 4 by
  `tools/headless/isolation.py`, which every driver must use.

## Known limitations (Phase 4)

- **Appearance and sound need a human.** Headless runs check palette, layout
  and behavior, not how the window looks or whether previews are audible.
  The compact layout was confirmed by hand on macOS (every tab fits at the
  default size). Native-style renders were checked only with the window
  inactive, where macOS draws the selected tab grey rather than in the accent
  color. Windows and Linux haven't been checked.
- **The live warning banner** appears only for changes made through Anki
  (the JSON editor, the menu toggle). A `meta.json` edited by hand while
  Anki runs is caught by the conflict check at save time instead.
- **OS notification previews** can't be tested offscreen (no system tray),
  and are verified only on macOS.
- **The CI job that runs the Qt tests** installs a few Linux Qt libraries.
  That job hasn't been run yet; the same tests pass locally against
  `aqt` 25.7.5 and 26.9.4.
- **Restore Defaults clears custom messages**, like Anki's own JSON editor.
  Cancel undoes it.

## Known limitations (Phase 5)

- **Estimates, not measurements.** Focus is "no distraction detected", and
  includes up to one threshold or grace period at the start of each
  detected distraction. Inactivity can be a hard card. See ANALYTICS.md.
- **About a second of resolution.** States are sampled on the 1 s tick and
  at review and focus events.
- **The card on screen when settings restart tracking isn't counted.** The
  restarted tracker doesn't know that card (a Phase 3.1 limitation), so its
  grade isn't a review attempt and doesn't resume a response sample. The
  next card is counted normally.
- **Unique cards aren't counted**, only grading attempts, because card IDs
  are never stored.
- **Auto-advance** reveals answers by itself; with it on, a revealed answer
  may count as resuming even if you weren't there.
- **Sessions over midnight** count entirely towards the day they started,
  and a wrong system clock at the start gives the wrong date.
- **Renamed or deleted profiles** leave their folder behind (under a key
  that no longer matches) until the add-on is removed.
- **Delivery confirmation is what the channels report.** The OS accepting a
  notification doesn't prove it was shown.
- **Up to 60 s is lost** if Anki quits unexpectedly. Time after the last
  checkpoint is never estimated.
- **A corrupted analytics file found while only reading** (analytics off)
  is set aside and replaced by an empty database: a file without records.
- **Verification.** The analytics logic, storage failure modes and both
  windows are tested automatically. Isolated headless runs in real Anki
  26.9.4 and 25.7.5 cover a full review with storage, the report, restore
  and deletion. Native macOS appearance was checked only in rendered images
  of hidden windows. Neither a person nor Windows or Linux has run it yet
  (DEVELOPMENT.md rows 74 onwards).

## Cross-platform notes (v0.3.0 review)

| Area | macOS | Windows | Linux | Handling |
|---|---|---|---|---|
| Focus detection | `applicationState()`; checked by hand | Same Qt API; automated only | Same API; X11 expected to work; **Wayland unverified** | Only asks whether Anki is active |
| In-app notice | Anki's tooltip; checked by hand | Same; automated only | Same; automated only | Never takes focus |
| OS notifications | `QSystemTrayIcon` (Qt uses the deprecated NSUserNotificationCenter); checked by hand | Tray balloon or toast; unverified | Needs a tray (SNI/XEmbed); stock GNOME has none, so it falls back to the in-Anki notice; unverified | `available()` checked first; failures logged, never raised; body escaped on Linux, where servers render markup |
| Natural voice (Phase 5.2B, private) | Qt Multimedia (FFmpeg backend bundled with Anki); playback checked headless with synthetic tones, and by hand with the private recordings | Same backend; automated (offscreen) only | Same backend; needs `libpulse.so.0`, without which Qt Multimedia doesn't load and the system voice is used; automated only | Lazy import; unavailable → system voice with a reason; two failed clips in a row → recordings off for the session |
| Speech | darwin (AVSpeechSynthesizer); checked by hand | SAPI/WinRT; unverified | speech-dispatcher, which must be installed; unverified | An engine that fails to load or reports `Error` turns voice off with a reason; overlap prevented by the busy guard and an explicit `stop()` |
| Paths | `pathlib` throughout | Same; read-only URIs use `Path.as_uri()` (drive letters fine; UNC shares untested) | Same | |
| SQLite | One worker thread per profile; short transactions; 2 s busy timeout | Open files block deletion and renames: connections are closed before deleting, setting aside, add-on updates and removal | Same as macOS | |
| CSV export | In place, previous contents restored on failure | A file open in another program fails cleanly | Same as macOS | |
| Shutdown | `profile_will_close` saves and closes (worker waits up to 3 s); the worker is a daemon thread | Same | Same | Unsaved time is at most one checkpoint (60 s) |
| Themes | Palette roles only; checked by hand in light and dark | Offscreen tests only | Offscreen tests only | A test forbids fixed colors |

"Checked by hand" means a person confirmed it on that platform. Everything
else is covered by automated, offscreen tests, which can't confirm sound,
notifications or native rendering.

## Known limitations (Phase 5.2B)

- **Recordings aren't distributable yet.** Only private prototype
  recordings exist (14 of 228 lines); the package never contains them until
  the voice is approved (see [VOICE.md](VOICE.md)).
- **Escalation counts above 9** and custom messages always use the system
  voice, so one message can switch from the natural voice to the system
  voice part-way.
- **Card audio always wins.** No message is spoken while card audio plays
  (unchanged since Phase 3), and Anki Bully's voice stops as soon as card
  audio starts (`av_player_did_begin_playing`). The rest of that message
  isn't spoken later.
- **Completion** comes from Qt's end-of-media status, with a deadline of the
  clip's length plus 3 s in case Qt never reports it.
- **First playback** creates the media player (about 70–90 ms on macOS,
  once per run); it is created in advance when the natural voice is chosen.
- **Windows and Linux** playback hasn't been heard by a person. Their CI
  runners have no audio output device: there, the tests prove that Ogg Opus
  decodes and that playback state, errors and release behave, not that
  anything is audible. Without a device, Qt plays a recording silently and
  reports its end on time, as system speech is silent there too.
