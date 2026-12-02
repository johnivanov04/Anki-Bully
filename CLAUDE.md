# CLAUDE.md

Guidance for AI coding agents working in this repository.

## Project

Anki Bully is a privacy-first Anki desktop add-on (Python, PyQt6 via `aqt.qt`)
that nudges users back to focus during reviews. Future companion mobile apps
will live under `mobile/`. Read `docs/ARCHITECTURE.md` and `docs/PRIVACY.md`
before making design changes.

Current phase: **Phase 1, review session tracking (done).** Review sessions
and inactivity are tracked in memory and only logged. Do not implement
later-phase features unless explicitly asked: interventions or notifications,
adaptive thresholds, window-focus tracking, persistent analytics, dashboards,
mobile. See `docs/ROADMAP.md`.

## Commands

Use the project venv (`.venv`, Python 3.12):

```bash
source .venv/bin/activate
python -m pip install --group dev   # first time only
ruff check .                         # lint
ruff format .                        # format (CI runs --check)
mypy                                 # strict type check (anki_bully + tests)
pytest                               # tests; no Anki install required
```

Run all four before reporting work as done.

## Architecture rules

- `anki_bully/core/` is pure Python. It must **never** import `aqt`, `anki`,
  `PyQt5` or `PyQt6`. `tests/test_architecture.py` enforces this.
- `anki_bully/integration/` is the only place that touches Anki. Keep it thin,
  import `aqt` types under `TYPE_CHECKING`, and accept `mw` as a parameter so
  it can be tested with fakes.
- `anki_bully/__init__.py` must stay side-effect free outside Anki (when `aqt`
  is missing or `aqt.mw is None`).
- Use relative imports inside `anki_bully/`. AnkiWeb installs the folder under
  a numeric ID, so the package name is not stable at runtime. Pass `__name__`
  to `mw.addonManager` APIs.
- Import Qt only via `from aqt.qt import ...`, never from `PyQt6` directly.
- No third-party runtime dependencies. Anki bundles everything the add-on can
  rely on.
- Code must run on Python 3.12 (dev) and 3.13 (bundled with Anki 25.07+).
- Keep `config.json`, `AddonConfig` defaults and `config.md` in sync (tested).
- Timing logic takes an injected `Clock`. Tests use `tests.fakes.FakeClock`
  and `FakeTimerFactory` and never `sleep()`.
- Hook callbacks live on `ReviewSessionController`. Register and remove them
  only in `integration/addon.py` (`_register_hooks`/`_unregister_hooks`), and
  update the hook table in `docs/ARCHITECTURE.md` plus
  `tests/fakes.FakeGuiHooks` when adding one. Verify new hook signatures
  against the minimum supported Anki (25.07) source.
- Hook callbacks must stay O(1) and never block the UI thread. Observe only:
  never use filters that alter scheduling (e.g. `reviewer_will_answer_card`).
- `setup()` must stay safe to call repeatedly (it tears down first).
- Keep the version in sync across `pyproject.toml`, `anki_bully/__init__.py`
  and `manifest.json` (tested).

## Privacy rules (non-negotiable)

- Never use webcam, microphone, screen capture, keylogging, or OS-wide
  app/URL tracking.
- Never store or log card/note content, deck names, or other personal data.
  Logs and analytics hold only timings, counts and event types. Card IDs may
  be held in memory to de-duplicate events but must never be logged
  (`test_logs_contain_no_card_ids`).
- No network calls except to explicitly paired local companion devices (a
  future phase). No mandatory cloud services, and no telemetry.
- Persistent data goes in `anki_bully/user_files/` only. Never write to the
  user's Anki collection.

## Safety

- Do not modify the user's Anki profile or collection
  (`~/Library/Application Support/Anki2`) or install packages globally.
- `anki_bully/meta.json` is the user's own config written by Anki; it is
  gitignored and must never be committed.
- Do not commit or push unless asked.

## References

- Add-on docs: https://docs.ankiweb.net/addons/ (formerly addon-docs.ankiweb.net)
- GUI hooks: https://github.com/ankitects/anki/blob/main/qt/tools/genhooks_gui.py
