# Contributing to Anki Bully

Thanks for helping. Bug reports, tested fixes, platform checks (especially
Windows and Linux) and message ideas are all welcome.

## Before you start

- Read the [privacy guarantees](docs/PRIVACY.md). Changes that weaken them
  aren't accepted: no camera, microphone, screen capture, keystroke logging,
  tracking of other apps or websites, network requests or telemetry, and no
  storing of card content, deck names or card IDs.
- For anything beyond a small fix, open an issue first so we can agree on the
  approach. New features follow the [roadmap](docs/ROADMAP.md).
- The architecture and its rules are in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)
  and [CLAUDE.md](CLAUDE.md). The most important ones:
  - `anki_bully/core/` is pure Python: no Anki or Qt imports.
  - `core/storage.py` is the only module that touches files.
  - Interventions never take keyboard focus, raise Anki or use modal dialogs.
  - Message text is never logged.
  - Focus analytics follow [docs/ANALYTICS.md](docs/ANALYTICS.md); change
    that document first.

## Setup

```bash
python3.12 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install --group dev
```

To also run the real-Qt tests (settings window, Focus Report), install Anki's
packages pinned to a supported release:

```bash
python -m pip install --group anki -c tools/ci/anki-26.9.4.txt
QT_QPA_PLATFORM=offscreen pytest
```

## Checks

All four must pass before a pull request is merged (CI runs them on Linux,
macOS and Windows, against Anki 25.7.5 and 26.9.4):

```bash
ruff check .
ruff format --check .
mypy
pytest
```

Tests never touch a real Anki profile or your own add-on data:
`tests/conftest.py` gives every test a temporary folder. Use the fake clock
and timers in `tests/fakes.py`, never `sleep()`. Tests that start a real Anki
must go through `tools/headless/isolation.py`.

## Messages

Built-in messages follow the content rules in `anki_bully/core/messages.py`
(checked by `tests/test_messages.py`):
- accurate for the kind of distraction
- phase-neutral
- no slurs, threats or self-harm
- profanity only in Ruthless

New messages are welcome in a pull request that keeps those tests passing.

## Pull requests

- Keep each pull request to one change, with tests.
- Update the docs it affects, and `CHANGELOG.md` under "Unreleased".
- Don't commit `anki_bully/meta.json`, anything in `anki_bully/user_files/`
  except `README.txt`, packages (`dist/`) or exports. Git already ignores
  them.
- By contributing, you agree that your contribution is licensed under the
  project's [MIT license](LICENSE).
