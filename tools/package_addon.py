"""Build an ``.ankiaddon`` that can never contain anyone's local data.

Usage:

    python tools/package_addon.py [output.ankiaddon]

The package is a zip of the add-on folder's *contents*. Files are chosen by
an allowlist (source, config, docs for the config editor, the manifest and
``user_files/README.txt``). Everything else is left out, notably:

- ``meta.json`` (Anki's copy of your settings, including custom messages);
- everything else in ``user_files/``: focus analytics and learned-timing
  databases, their SQLite side files (``-journal``, ``-wal``, ``-shm``),
  set-aside ``.corrupt`` copies, ``profile-key.salt`` and the profile folders;
- caches (``__pycache__``, ``.pyc``) and OS clutter (``.DS_Store``).

This matters most for a development checkout symlinked into Anki's add-ons
folder: there, ``anki_bully/user_files`` holds the developer's real data.
Symlinks are never followed, so nothing outside the add-on folder can be
pulled in.
"""

from __future__ import annotations

import sys
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ADDON = REPO / "anki_bully"
ALLOWED_TOP_LEVEL = {"config.json", "config.md", "manifest.json"}
ALLOWED_SUFFIXES = {".py"}
ALLOWED_USER_FILES = {"README.txt"}
EXCLUDED_PARTS = {"__pycache__"}


def package_files(addon: Path = ADDON) -> list[Path]:
    """Paths (relative to ``addon``) that belong in a release package."""
    chosen: list[Path] = []
    for path in sorted(addon.rglob("*")):
        relative = path.relative_to(addon)
        if path.is_symlink() or not path.is_file():
            continue
        if EXCLUDED_PARTS & set(relative.parts):
            continue
        if relative.parts[0] == "user_files":
            if len(relative.parts) == 2 and relative.name in ALLOWED_USER_FILES:
                chosen.append(relative)
            continue
        top_level_file = len(relative.parts) == 1 and relative.name in ALLOWED_TOP_LEVEL
        if top_level_file or relative.suffix in ALLOWED_SUFFIXES:
            chosen.append(relative)
    return chosen


def copy_addon(destination: Path, addon: Path = ADDON) -> list[Path]:
    """Copy the packaged files into ``destination`` (headless test installs)."""
    files = package_files(addon)
    for relative in files:
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((addon / relative).read_bytes())
    return files


def build(target: Path, addon: Path = ADDON) -> list[Path]:
    files = package_files(addon)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for relative in files:
            archive.write(addon / relative, relative.as_posix())
    return files


def main() -> None:
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO / "anki_bully.ankiaddon"
    files = build(target)
    print(f"Wrote {target} with {len(files)} files.")


if __name__ == "__main__":
    main()
