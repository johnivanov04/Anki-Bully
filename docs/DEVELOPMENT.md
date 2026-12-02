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
4. Check the log. It should contain `Anki Bully loaded (enabled=True).`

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
