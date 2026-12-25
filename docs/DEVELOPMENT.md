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

CI (`.github/workflows/ci.yml`) has four jobs:

| Job | What |
|---|---|
| `lint-and-test` | Ruff, format check, mypy and pytest on Python 3.12 and 3.13 (Linux, no Anki) |
| `anki` | pytest with real `aqt`/PyQt6, offscreen, on **Linux, macOS and Windows** × **Anki 25.7.5 (Qt 6.9.1) and 26.9.4 (Qt 6.11.2)**; mypy against both APIs on Linux |
| `package` | Builds the `.ankiaddon`, validates it, checks a second build is byte-identical, uploads it as an artifact |
| `install-lifecycle` | `tools/headless/run_install.py` on macOS with Anki 26.9.4 |

The Qt tests (`tests/test_settings_dialog_qt.py`, `tests/test_report_qt.py`,
`tests/test_voice_qt.py`) skip in the plain dev environment. To run them, install a supported Anki
release with the Qt it bundles (the same constraint files CI uses):

```bash
python3.13 -m venv /tmp/anki-26.9.4
/tmp/anki-26.9.4/bin/python -m pip install --group dev --group anki -c tools/ci/anki-26.9.4.txt
QT_QPA_PLATFORM=offscreen /tmp/anki-26.9.4/bin/python -m pytest
```

For an intermittent failure, `python tools/repeat_tests.py 10 --python
/tmp/anki-26.9.4/bin/python --logs /tmp/runs` runs the suite ten times,
keeps every run's complete log and lists each failing test with how often
it failed (crashes are reported, never retried).

Use `tools/ci/anki-25.7.5.txt` for the oldest supported release. Without the
constraints, pip picks the newest PyQt6 even for an old `aqt`, which isn't
what that Anki release ships.

**Layout tests** check geometry, not pixel sizes: at the minimum, default
and a wide window size, at 1.0×–2.8× text and at the text widths Windows CI
produced, in every Qt style available offscreen, nothing may extend past
the visible width, be squeezed below its minimum or be shorter than its
wrapped text (`tests/qt_layout.py`, `tests/test_responsive_qt.py`). Windows
CI's offscreen fonts draw text about 2.3× wider than macOS or Linux at the
same scale, so `qt_layout.sized_font` also sizes text by the pixel width of
a reference sentence (`WINDOWS_CI_TEXT`): what fails on Windows fails
locally too. A failing page prints its layout tree with each item's minimum
width (`qt_layout.explain_minimum_width`), which names the control that
can't shrink. The native macOS style isn't among them: Qt 6.9
crashes painting tabs with it on the offscreen platform, with or without the
add-on. Check it natively instead: manual rows 70–73, and when changing
layouts, run the same `qt_layout.clipped` check from a script on macOS
without `QT_QPA_PLATFORM`, with the window's `WA_DontShowOnScreen`
attribute set so nothing appears on screen.

**Crashes in CI:** the `anki` job runs `python -X faulthandler -m pytest -v`,
so a segmentation fault prints the Python stack and the last test name. To
reproduce a Linux-only crash locally, run the Qt tests repeatedly in an
Ubuntu 24.04 container with the same constraint file (a crash may take
dozens of runs to appear).

## Headless runs in a real Anki (safely isolated)

`tools/headless/run_phase4.py` starts a real Anki, offscreen, against a
throwaway folder, and drives the settings window, menu, previews and saving.
Before Anki starts, it calls `tools/headless/isolation.py`, which:
- refuses folders inside your real Anki data folder, or folders it didn't
  create
- gives the test Anki a random instance key
- disables Anki's "message the running instance" call

Without that last step, a second Anki raises or sends files to your open
Anki. Anki 25.07 ignores the environment variable meant to prevent it, which
is how an earlier test raised a user's window. If isolation can't be
guaranteed, the driver refuses to start Anki.

```bash
QT_QPA_PLATFORM=offscreen uv run -p 3.13 --no-project python \
  tools/headless/run_phase4.py /Applications/Anki.app/Contents/Resources/app_packages \
  /tmp/anki-bully-phase4
```

Headless runs check behavior, not appearance or sound. Offscreen Qt has no
system tray, and the driver keeps speech at volume 0.

`tools/headless/run_phase5.py` (same arguments, plus an optional folder for
PNG renders) covers local data. It does the following, all with the add-on
*copied* into the throwaway base, so its `user_files` live there too:
1. Turns on analytics and remembered timings.
2. Reviews scratch notes in the throwaway collection, waiting long enough
   to trigger inactivity and a message.
3. Checks the saved record: complete, reconciled, attempts, incident,
   confirmed delivery.
4. Opens the Focus Report from the menu, in light and dark themes.
5. Checks the settings "Your data" tab.
6. Restores timings after closing the profile data.
7. Deletes analytics and resets timings, checking the files are gone.
8. Scans the stored bytes for the profile name and the note text.

A fresh base can show a first-run dialog. The driver closes it, because
while any Anki window is in front, Anki Bully rightly pauses detection.

`tools/headless/run_voice.py` (same arguments) covers the natural voice
(Phase 5.2B) with **synthetic tones only**: the add-on is copied with the
packaging allowlist (so private recordings are never copied) and a test
voice of generated tones, one damaged file and one unsupported codec is
written into the copy. It checks real Qt Multimedia playback to the end of a
clip, the card-audio hook, checksum and codec fallbacks, the Settings voice
choice, release before an update, and teardown on removal. Volume is 0.

`tools/headless/run_companion.py` (same arguments) covers the phone
companion (Phase 6C): a simulated phone (`tests/companion_phone.py`,
synthetic events only) pairs over real TLS-PSK with the listener inside
Anki on this computer's local-network address, then checks the code
comparison, the 0600 key file, that the listener opens only while pairing
or reviewing, a phone episode with one intervention, breaks, Unpair, and
teardown on removal. It needs a local network address. CI runs it on macOS
after the install lifecycle test.

### Natural voice recordings (private, Phase 5.2B)

`python tools/voices/install_private_voice.py` copies the voice-lab
prototype clips into `anki_bully/voices/natural` (ignored by Git, never
packaged); `--remove` takes them out again. See [VOICE.md](VOICE.md). The
test suite doesn't use them: tests build their own synthetic voices in
temporary folders.

### Tests and your own data

`tests/conftest.py` gives every test a temporary add-ons folder, runs
storage inline (no thread) and fixes "today" to a known date. It also fails
any test that changes the repository's `anki_bully/user_files`. When the
add-on is symlinked into Anki for development, that folder holds *your*
analytics. Tests that need a real thread (`tests/test_profile_data.py`)
synchronise through the worker's `call()`, never `sleep()`.

To look at the Focus Report without Anki, render it offscreen with
synthetic data, as `tests/test_report_qt.py` does.

### Install, upgrade and removal

`tools/headless/run_install.py APP_PACKAGES BASE` runs nine stages, each in a
fresh isolated Anki:
1. install the v0.2.0 package (built from git)
2. configure it
3. upgrade to the working tree
4. use analytics and remembered timings
5. reinstall
6. verify the data survived, then disable
7. re-enable
8. remove (through Anki's delete hook)
9. check nothing is left

It uses Anki's real `addonManager.install()` (the code behind Install from
file) and replaces Anki's move-to-Trash with a deletion confined to the test
base, so your Trash is never touched. CI runs it on macOS.

All drivers set `QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu` through the
isolation guard. Offscreen, QtWebEngine's GPU process intermittently loses
its context and crashes Anki's own web views. That's a test-environment
issue, not an add-on one.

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

3. Start Anki. **Tools → Add-ons** should list **Anki Bully**, and **Tools**
   should have an **Anki Bully** submenu with **Settings…**.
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
  bytecode to `__pycache__/` inside the repo. Both are gitignored. So are
  your focus analytics and learned timings in `anki_bully/user_files/`.
- **Never "Install from file" or update over a symlinked dev install.** Anki
  would move `user_files` out of the repository and replace the symlink with
  a copy. Test packages in a separate data folder (`-b`, below).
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

Then set the config. The quickest way is **Shift**-click **Config** in Tools →
Add-ons (Anki's JSON editor); plain **Config** opens the settings window. Use:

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

### Phase 4: settings window

Click **Restore Defaults** and **Save** first, or start from your usual
settings. Rows 51–56 check how the window looks, rows 61–62 what you hear,
and the rest behavior that headless tests also cover.

| # | Do this | Expect |
|---|---|---|
| 51 | **Tools → Anki Bully → Settings…** | One window titled "Anki Bully Settings", with Personality / Detection / Alerts / Your data / Privacy tabs and "Enable Anki Bully" at the top. Choosing Settings again brings the same window forward, and never opens a second. |
| 52 | Switch Anki to dark mode (Preferences → Appearance), then reopen the window | It matches Anki's theme in both modes: readable text, no white boxes, no fixed colors. |
| 53 | Resize the window small and large; use **Tab**, the arrow keys and **Alt/⌥**+underlined letters | Tabs scroll rather than clip. Every control is reachable from the keyboard, and **Enter** saves. |
| 54 | Personality tab: pick each personality and use **Show more**; switch between Inactivity and Switching away | The examples change to that personality's messages. Ruthless shows "Warning: Contains profanity…". Friendly is selected by default. |
| 55 | Add two messages under **Inactivity**, edit one, remove the other. Add a 250-character message and Save. | Editing works inline. Saving is refused with "message N is longer than 200 characters" (your text isn't quoted); fix it, then Save. |
| 56 | Pick **Custom** with only an inactivity message | The examples show your line for Inactivity (marked "(yours)") and Friendly lines for Switching away. |
| 57 | Detection tab: change the threshold to 3600 and the grace period to 300 | The full ranges are accepted; the grace box greys out when focus-loss detection is off. |
| 58 | During a review, change only the personality and **Save** | The log says `applied without restarting the review session`. The review continues with the same session number. |
| 59 | During a review, change the threshold and **Save** | The log shows `Review session N ended (reconfigured)`, then session N+1 starts. The cooldown and escalation carry over. |
| 60 | Change something, then **Cancel** (or Esc). Then **Restore Defaults** and Cancel. | Nothing is saved either time. Restore Defaults only takes effect after Save. |
| 61 | Alerts tab: **Test voice** at 30% and at 80% | You hear a sample at those volumes, even with voice turned off. A second click while it's speaking says "Already speaking". Closing the window stops it. |
| 62 | **Test notification** | An in-app notice appears over the settings window, plus a macOS notification. The status line says what happened. |
| 63 | Get a live intervention, then open the settings and test | The cooldown isn't reset (next message timing unchanged). The session summary's distraction count is unchanged. |
| 64 | With the window open, **Shift**-click **Config** in Tools → Add-ons, change a value in the JSON and save it | The JSON editor opens (not the window). After saving, the settings window shows "changed elsewhere" with **Reload**. Saving from the window without reloading asks Save mine / Reload / Cancel. |
| 65 | Plain **Config** in Tools → Add-ons | Opens the settings window. |
| 66 | **Tools → Anki Bully → Enabled** off, then review | Nothing is tracked. The menu says "Anki Bully is turned off" and the break items are greyed. Turning it back on resumes tracking immediately. |
| 67 | Start a 5-minute break, reopen the menu after a while | The status line counts down ("On a break: 3:42 left"); End break works. |
| 68 | Add `"future_key": 1` in the JSON editor, then save from the settings window | `future_key` is still there afterwards. |
| 69 | Open the window on a laptop screen (or with a large display zoom) | It opens fully on screen (no more than ~90% wide, 85% tall). At the default size every tab fits without scrolling. |
| 70 | Shrink the window to its minimum | Each long tab shows a **More below ↓** button at the bottom; clicking it scrolls down, and it disappears at the end. Nothing scrolls sideways. |
| 71 | Look at each tab in light and dark mode | Section headings are bold, descriptions slightly smaller, and both are readable. Spin boxes are aligned and don't stretch. The Volume and "every" labels grey out with their controls. |
| 72 | Hover over "Learn my pace automatically", the cooldown and the OS notifications option | Tooltips give the details (the adaptive algorithm, cooldown recovery, "Experimental"). With VoiceOver on, the same text is read as the control's description. |
| 73 | Look at the tab bar in light and dark mode, with the window active and inactive | The selected tab is clearly distinguishable (macOS: the highlighted segment). There's a small gap between "Enable Anki Bully" and the tabs. |

### Phase 5: focus analytics and remembered timings

Start with both features off (the default). Rows 74–75 check that nothing
is stored; the rest need them on (Settings → Your data, then Save).

| # | Do this | Expect |
|---|---|---|
| 74 | With both off, review for a few minutes, then quit Anki | The add-on's `user_files` folder contains only `README.txt`. **Tools → Anki Bully → Focus Report…** says "Focus analytics are off" and offers Settings. |
| 75 | Settings → **Your data** | Both checkboxes are unchecked. "Where it's stored" says nothing is stored. Each checkbox has a tooltip (and VoiceOver description) saying what is saved. |
| 76 | Turn on **Save focus analytics**, Save, review ~10 cards; leave Anki for 20 s once, and once just look at a card for longer than the threshold | Focus Report → Today: 1 session, study time ≈ the session minus any break, 1–2 distraction incidents, review attempts = cards graded, messages delivered ≥ 1. The study-trend chart isn't shown for Today. |
| 77 | Switch periods with the mouse and the keyboard (Tab to the period bar, then the arrow keys; on Windows/Linux also Alt+underlined letter) | Each period updates. Rates show "—" with "Needs 5 minutes of study time" until you have 5 minutes. Comparisons appear only with ≥ 15 min in both periods. |
| 78 | Last 7 days: hover over a bar; then click the chart and use ← / → | A tooltip and the line under the chart give that day's estimated focus, detected distraction and incidents. With VoiceOver, the chart is announced with a summary. |
| 79 | Look at the report in light and dark mode (Preferences → Appearance), active and in the background | Text is readable; focus bars use the system accent color; distraction bars are hatched in the text color. No white boxes or fixed colors. |
| 80 | Shrink the report to its minimum, and open it on a small screen | Tiles reflow to two (or one) columns; **More below ↓** appears and scrolls; nothing scrolls sideways; the window fits the screen. |
| 81 | During a review, save a detection setting (e.g. the threshold), keep reviewing, then leave review | Still one session for that review. A distraction that was going on when you saved isn't counted twice. |
| 82 | Start a 1-minute break during a review | The report's subtitle mentions the break time. Nothing is detected during it. |
| 83 | Force-quit Anki during a review (⌘⌥⎋) after at least a minute, then reopen and open the report | The session appears, counted up to its last save (≤ 1 min missing), and the subtitle says one session ended unexpectedly. |
| 84 | Settings → Your data → turn analytics **off**, Save; review again | Nothing new is recorded (the files don't change). The report shows a banner: analytics are off, this is saved data. |
| 85 | **Export CSV…** (from the report or Settings), into Downloads or Documents | A CSV with one row per session and the columns in ANALYTICS.md, at exactly the name you chose (".csv" added by the dialog). It contains no card text, deck names, IDs or message text. The status says "Exported N sessions"; if macOS asks for permission first, it says it's still saving, then the file appears. The add-on log has an "Exported … to a CSV file" line. Cancelling clears the status line. |
| 86 | **Delete focus data…**, cancel once, then confirm | Cancel changes nothing. Confirming removes `analytics.sqlite3` and any `-journal` / `-wal` / `-shm` file from the folder shown in Settings; the report is empty. |
| 87 | Turn on **Remember learned timings**, Save; review ≥ 20 cards; note Settings → Your data ("Questions: learned …"); quit and reopen Anki | The same learning progress is shown after the restart, and inactivity uses the learned thresholds straight away. |
| 88 | **Reset learned timings…** | The progress returns to "0 of 20"; `timings.sqlite3` is gone; analytics are unaffected. |
| 89 | Turn remembering **off**, Save | `timings.sqlite3` is deleted; learning continues for this session. |
| 90 | With both on, switch profile (**File → Switch Profile**) and review in the other profile | Each profile has its own folder under `user_files/profiles/`. Its report and learned timings don't include the other's. The report window closes when you switch. |
| 91 | Sync with AnkiWeb, and look at the folder names | Nothing from `user_files` is synced (check on a second device). No folder or file name contains your profile name. |
| 92 | Update the add-on (install the same version again from a `.ankiaddon`) | Your focus data and learned timings are still there. |
| 93 | Remove the add-on | Its folder, including `user_files`, moves to the Trash. |

### Phase 5.2B: natural voice

Install the private recordings first (`python tools/voices/install_private_voice.py`),
with the add-on folder symlinked into Anki, and restart Anki. Turn on
**Read messages aloud** (Settings → Alerts). Rows 103–104 need a Windows or
Linux machine; on Windows and Linux, also repeat 105–112.

| # | Do this | Expect |
|---|---|---|
| 94 | Upgrade check: before choosing anything, open Settings → Alerts | **Voice type** shows **System voice**; voice alerts are as you left them (off for a new install). |
| 95 | Choose **Natural voice (AI-generated)** | The line below says "AI-generated voice; 14 of 228 messages are recorded…". The tooltip names Chatterbox Turbo and says these are private development recordings. With VoiceOver, the choice is read with the same description. |
| 96 | Friendly, kind **Inactivity**, **Test voice** at 80% | A natural recording plays (the status says "Playing the natural voice at 80% volume."). Lower the volume and test again: quieter. |
| 97 | Personality **Custom** with one message of your own, **Test voice** | The system voice reads your message, and the status explains why. |
| 98 | Save with Natural voice; review until an inactivity message for a recorded line appears (Friendly lines 1–3 of the prototype; keep reviewing, it's random) | The notice shows, and the natural voice says the same words. Unrecorded lines use the system voice. The two never overlap. |
| 99 | With escalation on, get a second distraction in a session | The main line plays (recorded or system), then the escalation line, which mentions "2". Nothing is cut off. |
| 100 | During a natural-voice message, flip to a card with audio (or press R to replay card audio) | Anki Bully stops at once; the card audio plays normally and isn't cut or skipped. |
| 101 | During a natural-voice message: start a break; then, separately, save a setting; leave review; switch profile | The voice stops each time; nothing plays afterwards. |
| 102 | Rename one `.ogg` in `anki_bully/voices/natural`, then trigger that line (or **Test voice** until it comes up) | The system voice reads it; the log says a recording is missing or failed its integrity check. Restore the file and restart Anki. |
| 103 | Windows: repeat 95, 96, 98 and 100 | Recordings play; card audio still wins. Note whether the first playback has a delay. |
| 104 | Linux (PulseAudio or PipeWire): repeat 95, 96, 98 and 100; then on a system without `libpulse` | Recordings play. Without `libpulse`, the line says "Natural voice unavailable: Qt Multimedia isn't available in this Anki" and the system voice is used. |

#### Card audio and output devices (Phase 5.2C)

Use a **scratch profile**, never your real one: File → Switch Profile → Add
→ "Bully audio test". In it, make two audio files with macOS's own voice
(any MP3 or OGG also works):

```bash
say -o ~/Desktop/bully-long.m4a --file-format=m4af "$(printf 'This is card audio. %.0s' {1..12})"
say -o ~/Desktop/bully-short.m4a --file-format=m4af "Short card audio."
```

Add a deck "Audio test" with three Basic notes, attaching files with the
editor's paperclip: (A) front `bully-long`, (B) front `bully-short` then
`bully-long` (two files, played in order), (C) no audio. Keep the deck's
"Don't play audio automatically" off. In Anki Bully's settings: Natural
voice, voice on at 50%, Friendly, fixed inactivity threshold 5 s (adaptive
off), cooldown 10 s, escalation on. Install the private recordings first
(`python tools/voices/install_private_voice.py`). Expected log lines are in
Tools → Add-ons → Anki Bully → View Files → the add-on log (or Anki's
debug console).

| # | Do this | Expect |
|---|---|---|
| 105 | On card C, wait for a natural-voice message; while it plays, press Space to answer so card A (long audio) comes up | Anki Bully stops within a moment of the card audio starting; the card audio plays from its start, uninterrupted. Log: `Card audio started; stopped Anki Bully's voice.` |
| 106 | On card A, let its long audio play and don't touch anything until an inactivity message is due | The notice appears, no voice at all while the card audio plays. Log: `voice skipped (card audio playing)`. The card audio isn't cut or restarted. |
| 107 | Card B (two files): while its first file plays, nothing else; when a message comes on card C, press R on card B's next showing during the message | After Anki Bully stops, Anki still plays both of card B's files, in order (its queue is untouched). |
| 108 | Get a second distraction in the session (escalation), and press R (replay card audio, on card A or B) while the *main* line plays | Both parts stop; the escalation line never plays afterwards, not even when the card audio ends. |
| 109 | During a natural-voice message, open Tools → Check Media (a progress window) and close it | No second voice starts and the message isn't cut off later; at most the message ends early. |
| 110 | During review with card A's audio playing, open Settings (Tools → Anki Bully → Settings…) → Alerts → **Test voice** | "Card audio is playing. Try again when it ends." Once it ends, Test voice plays; pressing R in the reviewer during the preview stops the preview. |
| 111 | Start Anki with the speakers as output. Then connect headphones (or pick another output in Control Center → Sound) and press **Test voice** with the natural voice | The recording plays in the headphones, like card audio does. (Before Phase 5.2C it stayed on the speakers.) |
| 112 | During a natural-voice message, unplug the headphones (or switch the output away) | Anki doesn't freeze; the message stops or goes silent and the channel is free again within the clip's length plus 3 s; the next message plays on the new output. |

Remove the private recordings when you're done if you'll build a package
from this folder (`--remove`); the build leaves them out anyway and says so.

Also check that no line contains card text, deck names, card IDs, message
text or the names of other applications.

### Phase 6C: phone companion (desktop side)

There's no phone app yet, so a simulated phone stands in for it. It sends
only events you type and reads nothing from your phone or computer. Run it
in a terminal on the same computer (Python 3.13):

```bash
uv run -p 3.13 --no-project python tools/companion_phone_sim.py --android   # or --iphone
```

Use a separate Anki data folder for these rows (macOS:
`open -n -a Anki --args -b ~/AnkiBullyTest`; see `docs/RELEASE.md` for
Windows and Linux) with the add-on folder symlinked in,
and a scratch deck. On macOS, allow the firewall prompt if one appears
("Accept incoming network connections"): that's the listener.

| # | Do this | Expect |
|---|---|---|
| 113 | Fresh install: Settings → Detection | **Phone companion** is off; "Pair phone…" and "Unpair" are disabled; nothing listens (`lsof -iTCP:47800 -sTCP:LISTEN` shows nothing). |
| 114 | Turn it on and save; reopen Settings | Status: "No phone paired yet."; still nothing listening outside reviews. |
| 115 | **Pair phone…** | A window with a QR code, a typed code, the address (this computer's local IP and port) and a 2:00 countdown. Now something listens on that address only, not on `127.0.0.1` or `*`. |
| 116 | In the simulator: `code <typed code> <address>` | Both show the same six-digit code. Choose **Codes match**: "Paired". The simulator says `paired`. |
| 117 | Pair again and choose **Don't match**; and once more, let the 2 minutes run out | Nothing is paired either time; the old pairing still works. The window says why. |
| 118 | Close the pairing window, start reviewing; then type `active` in the simulator | The simulator says `connected` and `desktop says: studying`. Settings shows "Android phone paired, connected, waiting for the phone.", then after `active` "…connected, monitoring." |
| 119 | Android: `pick`, wait for the message, then `drop` | One phone message (the right personality), spoken if voice is on (system voice). The Focus Report later shows the phone line. |
| 120 | `pick` while also inactive past your threshold | One message, not two. |
| 121 | `pick`, then `offline` and wait 60 s | The phone becomes unavailable (Settings), no further message, and the episode ends (no reminders keep coming). |
| 122 | Take a 1-minute break (Tools → Anki Bully) | The simulator says `break`, then `bye: session_end` and `disconnected`; `pick` says "not sent". After the break it reconnects by itself. |
| 123 | With an episode open, switch to another app and back, then change a detection setting (e.g. a threshold) and save | The simulator stays connected or reconnects with the **same** session; no second first message for the same episode (reminders continue its schedule); the Focus Report counts one incident and one phone episode. |
| 124 | Simulator `--iphone`: pair, review, `usage 30`, then `usage 30` again, then `usage 60` within the cooldown | One "…reached 30 seconds this session" message; the repeat is ignored; the 60 s report is dropped during the cooldown, not shown later. |
| 125 | Leave review (deck list), then quit Anki | The simulator disconnects each time; nothing listens afterwards. |
| 126 | **Unpair** in Settings while connected | Confirmation; the simulator disconnects at once and can't reconnect; `profiles/<key>/companion.json` is gone. |
| 127 | Pair, then switch to another Anki profile | That profile isn't paired (no file in its folder); switching back finds the pairing again. |
| 128 | Read the add-on log (`<Anki data folder>/logs/addons/<add-on>/`) | Lines about pairing, connections and monitoring, with no code, key, address of the phone, app names or message text. |
| 129 | Windows and Linux: rows 113–126 | Same results; note any firewall prompt (Windows Defender Firewall) and whether reviews start without delay. |

## Packaging

```bash
python tools/package_addon.py            # dist/anki_bully-<version>.ankiaddon and .sha256
python tools/package_addon.py --check dist/anki_bully-<version>.ankiaddon
```

The build refuses to run if the three version strings differ, the manifest
is invalid, or a module doesn't compile. It's reproducible: sorted entries,
fixed timestamps and permissions, and `.gitattributes` keeps LF line endings
on every platform, so the same commit gives the same bytes and checksum.
`--check` validates any package as Anki and AnkiWeb will see it:
- no top-level folder
- no `__pycache__` or `meta.json`
- no user data or symlinks
- no paths outside the folder
- matching versions

The release procedure is in [RELEASE.md](RELEASE.md).

The package is a zip of the add-on folder's *contents* (no top-level
folder), chosen by an allowlist: the Python modules, `config.json`,
`config.md`, `manifest.json` and `user_files/README.txt`. It never contains
`meta.json` (your settings and custom messages), anything else in
`user_files/` (analytics and timing databases, their `-journal` / `-wal` /
`-shm` side files, `.corrupt` copies, the profile-key salt, profile
folders), caches or symlinked files. This matters with a symlinked
development install, where `anki_bully/user_files` holds your real data;
`tests/test_packaging.py` checks the real folder. The headless drivers copy
the add-on into their throwaway base the same way.

Git ignores the same local data (and SQLite files, salts and exported
`anki-bully-focus*.csv` reports anywhere in the checkout).

## Versioning

The version appears in `pyproject.toml`, `anki_bully/__init__.py`
(`__version__`) and `anki_bully/manifest.json` (`human_version`). A test fails
if they disagree. Record each version's changes in `CHANGELOG.md`.
