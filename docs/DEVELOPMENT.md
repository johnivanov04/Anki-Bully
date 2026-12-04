# Development

## Prerequisites

- Python 3.12 (e.g. via pyenv or `uv python install 3.12`)
- Anki 25.07 or newer, only needed to try the add-on interactively
- pip ≥ 25.1, which adds `--group` support for `[dependency-groups]`

## Setup

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install --group dev
```

Optional: install Anki's own Python packages for editor completion and to
type-check against the real API. This is large because it pulls in PyQt6.

```bash
python -m pip install --group anki
```

With [uv](https://docs.astral.sh/uv/) the equivalent is
`uv venv -p 3.12 && uv pip install --group dev`.

Nothing is installed globally. Everything goes into `.venv`.

## Checks

```bash
ruff check .            # lint
ruff format --check .   # formatting (run `ruff format .` to fix)
mypy                    # strict type check of anki_bully/ and tests/
pytest                  # test suite; does not need Anki
```

CI (`.github/workflows/ci.yml`) runs the same checks on Python 3.12 and 3.13.
A second job installs `aqt` and runs mypy against Anki's real API.

## Loading the add-on into Anki (macOS)

Anki loads add-ons from `~/Library/Application Support/Anki2/addons21/`. You
can confirm the path in Anki via **Tools → Add-ons → View Files**. Symlinking
the repository's `anki_bully/` folder there lets Anki run your working copy
directly.

1. Start Anki once so the `Anki2` folder exists, then **quit Anki**.
2. From the repository root, create the symlink:

   ```bash
   ln -s "$(pwd)/anki_bully" \
     "$HOME/Library/Application Support/Anki2/addons21/anki_bully"
   ```

3. Start Anki. **Tools → Add-ons** should list **Anki Bully**.
4. Check the log. It should contain `Interventions active (personality=friendly, ...)`,
   `Review session tracking active (...)` and `Anki Bully loaded (enabled=True).`
   **Tools** should have an **Anki Bully** submenu.

   ```bash
   cat "$HOME/Library/Application Support/Anki2/logs/addons/anki_bully/anki_bully.log"
   ```

5. After code changes, restart Anki. Add-ons load only at startup.

To uninstall the dev copy, quit Anki and remove only the symlink. This leaves
your repository untouched:

```bash
rm "$HOME/Library/Application Support/Anki2/addons21/anki_bully"
```

Notes:

- Through the symlink, Anki writes your settings to `anki_bully/meta.json` and
  bytecode to `__pycache__/` inside the repo. Both are gitignored.
- Don't install the same add-on from AnkiWeb at the same time. It would load
  twice under a different folder name.
- To experiment without touching your real profile, Anki accepts
  `-b <folder>` to use a separate base folder. Symlink into
  `<folder>/addons21/` instead. This was verified with the PyPI `aqt` build
  (`anki -b /tmp/anki-dev` from a venv with `--group anki` installed). How to
  pass arguments through the macOS app bundle varies between releases.

## Manual verification

Watch the add-on log in a terminal while you use Anki, and **restart Anki
first** so the current code loads:

```bash
tail -F "$HOME/Library/Application Support/Anki2/logs/addons/anki_bully/anki_bully.log"
```

The add-on only observes the review screen and never writes to your
collection, but you can use a throwaway deck if you prefer. To see per-phase
details (each phase's duration and whether it was learned from), enable
debug logging in Anki's debug console (Cmd+Shift+; on macOS):

```python
mw.addonManager.toggle_debug_logging("anki_bully", True)
```

Then set the config (**Tools → Add-ons → Anki Bully → Config**) to:

```json
{"enabled": true, "inactivity_threshold_seconds": 10, "adaptive_inactivity": true,
 "focus_loss_detection": true, "focus_loss_grace_seconds": 5,
 "interventions_enabled": true, "personality": "friendly",
 "intervention_cooldown_seconds": 30, "escalation": false,
 "visual_notifications": true, "system_notifications": false,
 "voice_interventions": false, "voice_volume": 0.8,
 "custom_messages": {"inactivity": [], "focus_loss": [], "any": []}}
```

Saving applies the change immediately (the log shows `Configuration updated`).
Click **Restore Defaults** when you're done.

### Phase 1 regression

| # | Do this | Expect in the log |
|---|---|---|
| 1 | Open a deck and click **Study Now** | `Review session N started (fixed inactivity threshold 10 s, adaptive=True, focus-loss grace 5 s).` |
| 2 | Review a few cards, each within 10 s | No `Distraction` lines |
| 3 | Leave a question on screen for more than 10 s | Exactly **one** `Distraction incident 1 ... inactivity: ... (fixed threshold 10.0 s, phase=question)`, however long you wait |
| 4 | Reveal the answer, then wait more than 10 s | `Distraction incident 2 ... phase=answer`. The reveal closed incident 1. |
| 5 | Press **Esc** or click **Decks** | `Review session N ended (left_review): K review(s) ...`. K matches the cards you graded. |
| 6 | Study a *different* deck | A new session numbered `N+1` |
| 7 | Set `"enabled": false` and save | `Review session tracking disabled by configuration.`. Nothing is logged while reviewing. |
| 8 | Set `"enabled": true` and save on the review screen | A new session starts immediately |

### Phase 2: focus loss and legitimate interruptions

| # | Do this (during a review) | Expect |
|---|---|---|
| 9 | Cmd+Tab to another app for about 2 s, then back | No `Distraction` line. In debug mode: `Brief focus change (2.0 s) ignored.` |
| 10 | Switch to another app for about 8 s, then back | One `focus loss: Anki not active for 5.x s (grace 5 s ...)`, then `Returned to Anki after 8.x s away.` |
| 11 | Switch away for over 15 s | `focus loss` followed by `Distraction incident M ... (continued): inactivity ...`: **same incident number** |
| 12 | Come back, then leave again *without* answering | Since Phase 3.1: a **new** incident number (coming back ended the first one). Before 3.1 this was `(continued)`. |
| 13 | Answer the card, then switch away again for 8 s | A new incident number |
| 14 | Press **E** (edit card) or open **Browse**, and stay there 30+ s | No `Distraction` lines; Anki's own windows aren't distractions. In debug mode, that phase shows `excluded_interrupted`. |
| 15 | On a card with long audio, let it play past 10 s | No inactivity line while audio plays |
| 16 | Hide Anki (Cmd+H) for 8 s | Treated like switching away. (Minimizing with Cmd+M only counts once another app becomes active. See Known limitations in `docs/ARCHITECTURE.md`.) |

### Phase 2: adaptive thresholds

| # | Do this | Expect |
|---|---|---|
| 17 | Review 20+ cards at your normal pace, without leaving Anki | `Question-phase inactivity threshold is now adaptive: X s (from 20 observations).` and the same for `Answer-phase`. X is at least 25 s. |
| 18 | Idle on a question | The inactivity line now says `(adaptive threshold X s ...)`. With the 10 s fixed value it would have fired much earlier. |
| 19 | Leave review, then start studying again | At session end: `Adaptive timing history: question N/100, answer N/100 observations.` The new session uses the adaptive threshold from its first card. |
| 20 | Set `"adaptive_inactivity": false` and save | Inactivity lines say `fixed threshold 10.0 s` again. History is kept: turn it back on and it's adaptive immediately. |
| 21 | **File → Switch Profile**, then reopen the profile | `Adaptive timing history cleared (profile closed).`, and the next session starts on the fixed threshold |

### Phase 3: interventions

What automated and headless testing covered, and what only you can check:

- **Fully simulated (unit and integration tests):** engine decisions,
  messages, channel routing and failures, and break logic.
- **Headless runs on real Anki 26.9.4 and 25.7.5:** tooltips appeared
  without taking focus, and the menu, breaks and held messages worked. The
  macOS speech engine loaded and accepted text at volume 0. The tray
  reported "unavailable" offscreen, so only the fallback path was exercised.
- **Only these steps can verify:** that speech is audible, that OS
  notifications display, and how everything looks and feels.

| # | Do this (during a review) | Expect |
|---|---|---|
| 22 | Idle on a question for over 10 s, then press **Space**/**1–4** straight away | A small **Anki Bully** notice near the bottom-left of the window. Your key press still works, because the notice never takes focus. Log: `Intervention for distraction incident N ... (inactivity, friendly, escalation level 1): in-app.` |
| 23 | Keep idling | No second notice for the same incident |
| 24 | Answer, then idle again within 30 s of the first notice, then keep idling | No notice at first. Log: `... waits for the cooldown (X s left) ...`. When the 30 s are up, the notice appears (log: `after cooldown`). If you answer before then, it never appears (log: `ended before the cooldown did`). |
| 25 | Switch to another app for about 8 s, then come back | On return: a notice starting **While you were away:**. Log: `held until Anki is active`. |
| 26 | Set `"personality": "strict"`, then `"ruthless"` | The tone changes. Ruthless contains profanity, and the log says `Ruthless personality selected`. |
| 27 | Set `"escalation": true`. Cause 3 distractions at least 30 s apart, then leave and re-enter review | The 2nd and 3rd messages end with a count ("That's 2 distractions this session..."). In the new session, the first message has no count. |
| 28 | Set `"personality": "custom"` and `"custom_messages": {"any": ["Testing my own line"]}` | Your line appears. The log says `custom message`. `grep -c "Testing my own line"` on the log prints `0`. |
| 29 | Set `"interventions_enabled": false` | No notices. `Distraction incident` lines are still logged. |

**Voice** (set `"voice_interventions": true, "voice_volume": 0.5`):

| # | Do this | Expect |
|---|---|---|
| 30 | Save the config | `Speech engine ready (darwin, volume 50%).` |
| 31 | Idle past the threshold | You **hear** the same message that's shown. Nothing freezes. |
| 32 | Switch away for 8 s | You hear the message while in the other app. |
| 33 | On a card with long audio, switch away while it plays | No speech over the card audio. Log: `voice skipped (card audio playing)`. |
| 34 | While a message is being spoken, start a break or press **Esc** | Speech stops immediately. |

**System notifications, experimental** (set `"system_notifications": true`):

| # | Do this | Expect, and please report what actually happens |
|---|---|---|
| 35 | Switch away for 8 s during a review | Ideally, a macOS notification titled "Anki Bully". macOS may first ask to allow notifications for Anki. While reviewing, an Anki Bully icon shows in the menu bar; it disappears when you leave review. If no notification appears, you get the **While you were away** notice on return instead. |

**Breaks** (Tools → Anki Bully):

| # | Do this | Expect |
|---|---|---|
| 36 | **Take a 1-minute break**, then idle and switch apps | The notice `Break started: 1 minute...`. No `Distraction` lines or messages during the break. Reopening the menu shows `End break now (0:xx left)`. |
| 37 | Let it expire while on the review screen | A `Break over` notice and `Break over (time is up)` in the log. The next inactivity message needs a full 10 s of new idling. |
| 38 | **Take a 10-minute break**, then **End break now** | `Break ended early after N s.` |
| 39 | Start a break, then save the config | The break continues (the menu still counts down). |
| 40 | Start a break, then **File → Switch Profile** | `Break cancelled (profile closed).` |
| 41 | With debug logging, review cards during a break | Phases show `excluded_break`. |

### Phase 3.1: intervention reliability

Use `"intervention_cooldown_seconds": 30` and `"system_notifications": true`
(already verified on your Mac). Add `"voice_interventions": true` if you want
to hear it.

| # | Do this | Expect |
|---|---|---|
| 42 | **The original bug.** Idle on a question until a notice appears. Within about 15 s, reveal the answer and switch to Chrome. Stay there about 60 s. | Log: `incident 2 waits for the cooldown (N s left)`. When the cooldown ends, **while you're still in Chrome**, a macOS notification (and speech) arrives. Log: `(focus_loss, ..., after cooldown; 2 this session)`. |
| 43 | Same as 42, but come back to Anki and reveal or grade before the cooldown ends | No late notification. Log: `Distraction incident 2 ended before the cooldown did; no intervention needed.` |
| 44 | Switch to Chrome for 8 s, back for 3 s, then to Chrome again for 8 s, **without grading**. Repeat a few times, spacing absences more than 30 s apart. | Each absence is a **new** incident number, and each gets its own notification. Absences inside the cooldown wait, and are delivered only if you're still away when it ends. |
| 45 | Set `"persistent_reminders": true` and stay in Chrome for 2 minutes | A notification at 5 s, then a "still ..." reminder about every 30 s. Log: `reminder 1`, `reminder 2`, ... The incident count in the session summary stays 1. |
| 46 | Same as 45, then come back to Anki | Reminders stop at once. If you then stay idle in Anki, a *new* inactivity notice comes after the threshold, because coming back starts a fresh idle period. |
| 47 | With reminders on, start a break or leave review while being reminded | Reminders and speech stop immediately. |
| 48 | Set `"personality": "custom"` with one long line in `custom_messages` (about 35 words), plus `"voice_interventions": true`, `"persistent_reminders": true`, `"reminder_interval_seconds": 10`, `"intervention_cooldown_seconds": 10`. Then stay away. | The long line is never cut off by, or spoken over, the next reminder. Log: `voice skipped (already speaking)` for reminders that land mid-sentence. |
| 49 | Trigger a notice, then within 30 s change `personality` and save the config while reviewing. Then switch away. | No message on saving. The next message waits out the **original** cooldown, uses the new personality, and with `"escalation": true` continues the count (log: `N this session`). |
| 50 | **File → Switch Profile** and reopen during a cooldown | The next distraction gets a message immediately; the cooldown and counts were reset. |

Also check that no line contains card text, deck names, card IDs, message
text or the names of other applications.

## Packaging (manual, for now)

An `.ankiaddon` file is a zip of the add-on folder's *contents*, with no
top-level folder and no `__pycache__` or `meta.json`:

```bash
cd anki_bully
zip -r ../anki_bully.ankiaddon . -x '__pycache__/*' '*/__pycache__/*' 'meta.json' 'user_files/*' \
  && zip ../anki_bully.ankiaddon user_files/README.txt
```

## Versioning

The version appears in `pyproject.toml`, `anki_bully/__init__.py`
(`__version__`) and `anki_bully/manifest.json` (`human_version`). A test fails
if they disagree.
