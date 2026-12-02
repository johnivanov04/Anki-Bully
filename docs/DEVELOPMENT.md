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
4. Check the log. It should contain
   `Review session tracking active (inactivity threshold 60 s).` and
   `Anki Bully loaded (enabled=True).`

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
 "focus_loss_detection": true, "focus_loss_grace_seconds": 5}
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
| 12 | Come back, then leave again *without* answering | Another focus-loss line with `(continued)` and the same incident number |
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

Also check that no line contains card text, deck names, card IDs or the names
of other applications.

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
